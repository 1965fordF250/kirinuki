#!/usr/bin/env python3
"""Beat-synced montage: several clips cut to a song, each goal landing on a beat.

  .venv/bin/python montage.py test-clips/Shorts/{1,2,3,4,5}.mp4 --music "song.mp3"

Each clip gets a slot of N beats (default 8): build-up at normal speed, the goal
on beat 4 of the slot (beat 1 of the second bar), then slow-mo until a hard cut on
the next downbeat. The song's drop lands on the first goal.

Needs the captions venv (.venv) because beat detection uses librosa.
"""

import argparse
import json
import subprocess
import sys
from pathlib import Path

import autoshorts as A

ROOT = A.ROOT


# ---------------------------------------------------------------- music analysis

def analyse_song(path):
    try:
        import librosa
        import numpy as np
    except ImportError:
        A.die("montage needs librosa:  .venv/bin/pip install librosa")
    y, sr = librosa.load(str(path), sr=22050, mono=True)
    _, beats = librosa.beat.beat_track(y=y, sr=sr, units="time")
    rms = librosa.feature.rms(y=y, hop_length=512)[0]
    t = librosa.times_like(rms, sr=sr, hop_length=512)

    def energy(a, b):
        m = (t >= a) & (t < b)
        return 20 * np.log10(rms[m].mean() + 1e-9) if m.any() else -99

    dur = len(y) / sr
    loud = [energy(beats[i], beats[i + 8]) for i in range(len(beats) - 8)]
    peak = max(loud)
    best, drop_i = -1e9, None
    for i in range(8, len(beats) - 8):
        if not (0.1 * dur < beats[i] < 0.85 * dur):
            continue
        rise = loud[i] - energy(beats[i - 8], beats[i])
        # a drop is a big jump *into* one of the loudest parts of the song
        score = rise + 1.0 * (loud[i] - peak)
        if score > best:
            best, drop_i = score, i
    return [float(b) for b in beats], drop_i


# ---------------------------------------------------------------- per-clip slot

def slot_filters(k, clip, info, goal, t_slot, t_goal, cfg, style, layout, slow):
    """Filters turning input k into [mv{k}][ma{k}], exactly t_slot seconds long,
    with the goal at t_goal (slot-local)."""
    O = cfg["output"]
    W, H, fps = O["width"], O["height"], O["fps"]
    fx = style["goal_fx"]
    m = cfg["montage"]
    # without slow-mo the "slow" part simply plays at normal speed
    f_slow = m["slowmo_factor"] if slow else 1.0
    lead = m["slow_lead"]                      # slow-mo starts this long before the goal

    slow_out_start = max(0.0, t_goal - lead / f_slow)
    src_slow_start = goal - lead
    src_norm_start = src_slow_start - slow_out_start
    if src_norm_start < 0:                     # not enough build-up: start at 0
        src_norm_start = 0.0
    src_slow_end = src_slow_start + (t_slot - slow_out_start) * f_slow
    src_slow_end = min(src_slow_end, info["duration"])
    # output time where the goal actually lands (may be early if build-up was short)
    actual_goal = (src_slow_start - src_norm_start) + lead / f_slow

    lay = A.layout_filter(info, layout, W, H).replace("[0:v]", f"[{k}:v]").replace(
        "[lay]", f"[lay{k}]").replace("[bgsrc]", f"[bgsrc{k}]").replace(
        "[fgsrc]", f"[fgsrc{k}]").replace("[bg]", f"[bg{k}]").replace("[fg]", f"[fg{k}]")
    f = [lay,
         f"[lay{k}]{A.grade_filter(style['grade'])},fps={fps},split=2[n{k}][s{k}]",
         f"[n{k}]trim={A.num(src_norm_start)}:{A.num(src_slow_start)},setpts=PTS-STARTPTS[nv{k}]",
         f"[s{k}]trim={A.num(src_slow_start)}:{A.num(src_slow_end)},"
         f"setpts=(PTS-STARTPTS)/{A.num(f_slow)},fps={fps}[sv{k}]",
         f"[nv{k}][sv{k}]concat=n=2:v=1:a=0,"
         f"tpad=stop_mode=clone:stop_duration={A.num(t_slot)},"
         f"trim=0:{A.num(t_slot)},setpts=PTS-STARTPTS[cv{k}]"]

    # effects in slot time: entry punch on the cut + goal punch/flash/shake + beat pulses
    G = A.num(actual_goal)
    R, D, Z = A.num(fx["zoom_rise"]), A.num(fx["zoom_decay"]), A.num(fx["zoom_amount"])
    bt = A.num(m["_beat"])
    goal_env = f"if(lt(it,{G}-{R}),0,if(lt(it,{G}),(it-({G}-{R}))/{R},exp(-(it-{G})/{D})))"
    entry = f"{A.num(m['cut_punch'])}*exp(-it/0.12)"
    pulse = f"{A.num(m['beat_pulse'])}*exp(-mod(it,{bt})/0.07)*lt(it,{G}-0.3)"
    zoom = f"1+{Z}*{goal_env}+{entry}+{pulse}"
    shake = (f"{A.num(fx['shake_px'] * 2)}*sin(it*53)*exp(-(it-{G})*{A.num(fx['shake_decay'])})"
             f"*gte(it,{G})")
    shake_y = shake.replace("sin(it*53)", "cos(it*41)")
    L = A.num(fx["flash_length"])
    flash = (f"{A.num(fx['flash'])}*max(0,1-(t-{G})/{L})*gte(t,{G})"
             f"+{A.num(m['cut_flash'])}*max(0,1-t/0.06)")
    sat = f"1+{A.num(fx['saturation_kick'])}*max(0,1-(t-{G})/({L}*4))*gte(t,{G})"
    f.append(f"[cv{k}]scale={W * 2}:{H * 2}:flags=bicubic,"
             f"zoompan=z='{zoom}':d=1:s={W}x{H}:fps={fps}"
             f":x='iw/2-iw/zoom/2+{shake}':y='ih/2-ih/zoom/2+{shake_y}',"
             f"eq=brightness='{flash}':saturation='{sat}':eval=frame,"
             f"format=yuv420p,setsar=1[mv{k}]")

    # clip audio follows the same timing (slow part pitched down)
    SR = A.SR
    a_in = f"{k}:a" if info["has_audio"] else None
    if a_in:
        f.append(f"[{a_in}]aresample={SR},aformat=channel_layouts=stereo,asplit=2[na{k}][sa{k}]")
        f.append(f"[na{k}]atrim={A.num(src_norm_start)}:{A.num(src_slow_start)},"
                 f"asetpts=PTS-STARTPTS[naa{k}]")
        if slow:   # slowed part: drop the clip audio, music carries it
            f.append(f"[sa{k}]anullsink")
            f.append(f"[naa{k}]apad,atrim=0:{A.num(t_slot)},asetpts=PTS-STARTPTS,"
                     f"afade=t=out:st={A.num(max(0, slow_out_start - 0.05))}:d=0.05[ma{k}]")
        else:
            f.append(f"[sa{k}]atrim={A.num(src_slow_start)}:{A.num(src_slow_end)},"
                     f"asetpts=PTS-STARTPTS[saa{k}]")
            f.append(f"[naa{k}][saa{k}]concat=n=2:v=0:a=1,apad,atrim=0:{A.num(t_slot)},"
                     f"asetpts=PTS-STARTPTS[ma{k}]")
    else:
        f.append(f"anullsrc=r={SR}:cl=stereo,atrim=0:{A.num(t_slot)}[ma{k}]")
    return f, actual_goal, src_norm_start


# ---------------------------------------------------------------- main

def main():
    cfg = json.loads((ROOT / "config.json").read_text())
    p = argparse.ArgumentParser(description="Beat-synced montage Short.")
    p.add_argument("clips", nargs="+", type=Path)
    p.add_argument("--music", default="random")
    p.add_argument("--style", default="rocket-league", choices=sorted(cfg["styles"]))
    p.add_argument("--layout", default=cfg["defaults"]["layout"], choices=["zoom", "fit"])
    p.add_argument("--beats", type=int, default=cfg["montage"]["beats_per_clip"],
                   help="beats per clip slot (8 = two bars)")
    p.add_argument("--slowmo", default=None,
                   help="which clips get slow-mo, e.g. '1' or '1,4' ('none' for no slow-mo); "
                        "default from config")
    p.add_argument("--drop", type=float, help="time of the song's drop in seconds (override)")
    p.add_argument("--out", type=Path, default=ROOT / "output" / "montage.mp4")
    p.add_argument("--preview", action="store_true")
    args = p.parse_args()

    style = cfg["styles"][args.style]
    m = cfg["montage"]
    clips = [c.resolve() for c in args.clips]
    for c in clips:
        if not c.exists():
            A.die(f"not found: {c}")

    # goal times: goals.json next to the clips, else auto-detect
    goals = {}
    for folder in {c.parent for c in clips}:
        gj = folder / "goals.json"
        if gj.exists():
            for name, t in json.loads(gj.read_text()).items():
                goals[str(folder / name)] = float(t)

    import random
    track, _ = A.pick_music(args.music, random.Random())
    if not track:
        A.die("montage needs a song (put one in music/ or pass --music)")
    print(f"analysing {track.name}...")
    beats, drop_i = analyse_song(track)
    if args.drop is not None:
        drop_i = min(range(len(beats)), key=lambda i: abs(beats[i] - args.drop))
    bt = (beats[-1] - beats[0]) / (len(beats) - 1)
    m["_beat"] = bt
    print(f"   {60 / bt:.0f} BPM, drop at {beats[drop_i]:.2f}s")

    # Slot k covers beats [s_k, s_k + N); its goal is on beat s_k + goal_beat.
    # First goal on the drop -> first slot starts goal_beat beats before the drop.
    N, gb = args.beats, m["goal_beat"]
    first = drop_i - gb
    if first < 0:
        A.die("drop is too close to the start of the song")
    music_start = beats[first]
    n = len(clips)
    need = first + N * n + m["outro_beats"]
    if need >= len(beats):
        A.die("song too short for this many clips after the drop")

    spec = args.slowmo if args.slowmo is not None else ",".join(map(str, m["slowmo_clips"]))
    slow_set = set() if spec in ("", "none") else {int(x) for x in spec.split(",")}

    O = cfg["output"]
    fps = O["fps"]
    inputs, f = [], []
    for k, clip in enumerate(clips):
        info = A.probe(clip)
        goal = goals.get(str(clip))
        if goal is None:
            goal, _ = A.detect_goal(clip, info["duration"])
            goal -= style["goal_fx"].get("reaction_lag", 0.0)
        s = first + k * N
        e = s + N + (m["outro_beats"] if k == n - 1 else 0)
        t_slot = beats[e] - beats[s]
        slow = (k + 1) in slow_set
        # Goal normally on beat `gb`. If the clip ends too soon after the goal (or starts
        # too soon before it), move the goal to another beat so no frames freeze.
        # Slot 1 stays put: its goal is the song's drop.
        k_gb = gb
        if k > 0 and not slow:
            order = list(range(gb, e - s)) + list(range(gb - 1, 0, -1))
            for cand in order:
                tg = beats[s + cand] - beats[s]
                if t_slot - tg <= info["duration"] - goal + 0.05 and tg <= goal + 0.05:
                    k_gb = cand
                    break
        t_goal = beats[s + k_gb] - beats[s]
        inputs += ["-i", str(clip)]
        sf, actual, src0 = slot_filters(k, clip, info, goal, t_slot, t_goal, cfg, style,
                                        args.layout, slow)
        f += sf
        late = "" if abs(actual - t_goal) < 0.02 else \
            f"  (only {goal:.1f}s of build-up, goal lands {t_goal - actual:.2f}s early)"
        short = "" if slow or t_slot - t_goal <= info["duration"] - goal + 0.05 else \
            f"  (clip ends {t_slot - t_goal - (info['duration'] - goal):.2f}s early, last frame held)"
        print(f"   slot {k + 1}: {clip.name}  {t_slot:.2f}s, goal {goal:.2f}s -> "
              f"beat {k_gb + 1}{' + slow-mo' if slow else ''}{late}{short}")

    total = beats[first + N * n + m["outro_beats"]] - music_start
    f.append("".join(f"[mv{k}][ma{k}]" for k in range(n)) +
             f"concat=n={n}:v=1:a=1[vout][clipa]")
    mi = n
    inputs += ["-ss", A.num(music_start), "-i", str(track)]
    fo = m["fade_out"]
    f.append(f"[clipa]volume={A.num(m['clip_volume'])}[ca]")
    f.append(f"[{mi}:a]aresample={A.SR},aformat=channel_layouts=stereo,"
             f"atrim=0:{A.num(total)},asetpts=PTS-STARTPTS,volume={A.num(m['music_volume'])},"
             f"afade=t=out:st={A.num(total - fo)}:d={A.num(fo)}[mus]")
    f.append(f"[ca][mus]amix=inputs=2:duration=longest:normalize=0,"
             f"loudnorm=I={O['loudness_lufs']}:TP=-1.5:LRA=11,aresample={A.SR}[aout]")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    preset, crf = ("veryfast", O["crf"] + 4) if args.preview else (O["preset"], O["crf"])
    cmd = (["ffmpeg", "-y", "-hide_banner", "-v", "error", "-stats"] + inputs +
           ["-filter_complex", ";".join(f), "-map", "[vout]", "-map", "[aout]",
            "-t", A.num(total), "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-r", str(fps), "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
            str(args.out.resolve())])
    print(f"rendering {total:.1f}s montage...")
    subprocess.run(cmd, check=True)
    print(f"saved {args.out}")


if __name__ == "__main__":
    main()
