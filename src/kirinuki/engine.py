"""Video side: probing clips, finding the goal, planning a beat-synced edit and rendering it.

Everything is done with ffmpeg filter graphs; nothing here touches the UI.
"""
import json
import math
import os
import shutil
import subprocess
import tempfile
import threading
import time

import numpy as np

from . import system

SR = 48000
W, H, FPS = 1080, 1920, 60

STYLES = {
    "rocket-league": {
        "label": "Rocket League",
        "grade": {"contrast": 1.25, "saturation": 1.6, "brightness": 0.0, "gamma": 1.08,
                  "s_curve": True, "teal_orange": 0.06, "sharpen": 0.8, "vignette": True},
        "fx": {"zoom_amount": 0.25, "zoom_rise": 0.1, "zoom_decay": 0.8, "flash": 0.7,
               "flash_length": 0.08, "shake_px": 18, "shake_decay": 5.0, "saturation_kick": 0.5},
    },
    "clean": {
        "label": "Clean",
        "grade": {"contrast": 1.08, "saturation": 1.15, "brightness": 0.0, "gamma": 1.0,
                  "s_curve": False, "teal_orange": 0.0, "sharpen": 0.4, "vignette": False},
        "fx": {"zoom_amount": 0.12, "zoom_rise": 0.1, "zoom_decay": 0.6, "flash": 0.35,
               "flash_length": 0.06, "shake_px": 0, "shake_decay": 5.0, "saturation_kick": 0.2},
    },
}

MONTAGE = {"goal_beat": 4, "outro_beats": 2, "slowmo_factor": 0.45, "slow_lead": 0.2,
           "cut_punch": 0.12, "cut_flash": 0.25, "beat_pulse": 0.03}
REACTION_LAG = 0.3          # the loudness jump is usually the cheer; the goal is just before


class RenderError(Exception):
    pass


class Cancelled(Exception):
    pass


def num(x):
    """Format a number for an ffmpeg expression."""
    x = float(x)
    return str(int(x)) if x == int(x) else f"{x:.4f}".rstrip("0").rstrip(".")


# ------------------------------------------------------------------ clips
def probe(path):
    p = system.run([system.tool("ffprobe"), "-v", "error", "-show_entries",
                    "stream=codec_type,codec_name,width,height,r_frame_rate:"
                    "stream_side_data=rotation:format=duration", "-of", "json", path])
    if p.returncode != 0:
        raise ValueError("Not a video ffmpeg can read: " + os.path.basename(path))
    data = json.loads(p.stdout or "{}")
    info = {"duration": float(data.get("format", {}).get("duration") or 0), "has_audio": False}
    for s in data.get("streams", []):
        if s.get("codec_type") == "video" and "width" not in info:
            w, h = int(s["width"]), int(s["height"])
            rot = 0
            for sd in s.get("side_data_list", []) or []:
                rot = abs(int(sd.get("rotation", 0) or 0))
            if rot in (90, 270):
                w, h = h, w
            info.update(width=w, height=h, vcodec=s.get("codec_name"))
        elif s.get("codec_type") == "audio":
            info["has_audio"] = True
    if "width" not in info or info["duration"] <= 0:
        raise ValueError("No video in " + os.path.basename(path))
    info["vertical"] = info["width"] / info["height"] < 0.75
    return info


def _audio_envelope(path, rate=8000, win=0.05):
    p = system.run([system.tool("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1",
                    "-ar", str(rate), "-f", "s16le", "-"], binary=True)
    x = np.frombuffer(p.stdout, dtype=np.int16).astype(np.float32)
    n = int(rate * win)
    k = len(x) // n
    if k == 0:
        return np.zeros(0)
    rms = np.sqrt((x[:k * n].reshape(k, n) ** 2).mean(axis=1)) + 1e-6
    return 20 * np.log10(rms / 32768)


def detect_goal(path, duration):
    """Guess the big moment from loudness: the earliest strong jump that stays loud
    (goal explosion + reaction). Replays repeat the explosion later, demos are short
    spikes. Returns (seconds, confidence 0..1)."""
    win = 0.05
    env = _audio_envelope(path)
    if len(env) < 20:
        return duration * 0.5, 0.0
    before, after, hold = 10, 4, int(1.5 / win)
    start = max(before, int(0.6 / win))
    end = len(env) - after - int(0.3 / win)
    if end <= start:
        return duration * 0.5, 0.0
    c = np.concatenate([[0.0], np.cumsum(env)])

    def mean(a, b):
        b = min(b, len(env))
        return (c[b] - c[a]) / max(1, b - a)

    idx = np.arange(start, end)
    loud = np.array([mean(i, i + after) for i in idx])
    jump = loud - np.array([mean(i - before, i) for i in idx])
    sustain = np.array([mean(i, i + hold) for i in idx])
    score = jump + 0.15 * loud
    b = int(np.argmax(score))
    for j in range(len(idx)):
        lo, hi = max(0, j - 10), min(len(idx), j + 11)
        if jump[j] != jump[lo:hi].max():
            continue                                    # not a local peak
        if jump[j] >= 0.7 * jump[b] and loud[j] >= loud[b] - 6 and sustain[j] >= sustain[b] - 2:
            b = j
            break
    conf = max(0.0, min(1.0, (score[b] - 3) / 15))
    t = max(0.0, idx[b] * win - REACTION_LAG)
    return round(t, 2), round(conf, 2)


def thumbnail(path, t, out):
    system.run([system.tool("ffmpeg"), "-v", "error", "-y", "-ss", num(max(0, t)), "-i", path,
                "-frames:v", "1", "-vf", "scale=-2:320", "-q:v", "4", out])
    return os.path.exists(out)


def browser_preview(path, out):
    """Small H.264 copy for clips the browser can't play directly (mkv, flv, HEVC...)."""
    p = system.run([system.tool("ffmpeg"), "-v", "error", "-y", "-i", path, "-vf", "scale=-2:720",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "26", "-c:a", "aac",
                    "-b:a", "128k", "-movflags", "+faststart", out])
    return p.returncode == 0


# ------------------------------------------------------------------ filters
def layout_filter(src, dst, info, layout):
    fill = f"scale={W}:{H}:force_original_aspect_ratio=increase:flags=lanczos,crop={W}:{H},setsar=1"
    if info["vertical"] or layout == "zoom":
        return [f"[{src}]{fill}[{dst}]"]
    return [f"[{src}]split=2[{dst}b0][{dst}f0]",
            f"[{dst}b0]{fill},gblur=sigma=40,eq=brightness=-0.12:saturation=1.2[{dst}b]",
            f"[{dst}f0]scale={W}:-2:flags=lanczos,setsar=1[{dst}f]",
            f"[{dst}b][{dst}f]overlay=(W-w)/2:(H-h)/2[{dst}]"]


def grade_filter(g):
    parts = [f"eq=contrast={num(g['contrast'])}:saturation={num(g['saturation'])}"
             f":brightness={num(g['brightness'])}:gamma={num(g['gamma'])}"]
    if g.get("s_curve"):
        parts.append("curves=master='0/0 0.25/0.19 0.5/0.5 0.75/0.83 1/1'")
    to = g.get("teal_orange", 0)
    if to:
        parts.append(f"colorbalance=rs={num(-to)}:bs={num(to * 1.3)}:rh={num(to)}:bh={num(-to * 0.8)}")
    if g.get("sharpen"):
        parts.append(f"unsharp=5:5:{num(g['sharpen'])}")
    if g.get("vignette"):
        parts.append("vignette=angle=PI/5")
    return ",".join(parts)


def segment_filters(k, info, goal, t_slot, t_goal, style, layout, slow=False,
                    beat=None, beat_phase=0.0, cut_fx=True):
    """Input k -> [mv{k}][ma{k}], exactly t_slot seconds, with the goal at t_goal.

    Plays at normal speed (or slow-mo after the goal when slow=True), holds the last
    frame if the clip runs out, and adds the goal punch, flash and shake, a punch on the
    cut, and small zoom pulses on the beat before the goal."""
    m = MONTAGE
    fx = style["fx"]
    f_slow = m["slowmo_factor"] if slow else 1.0
    lead = m["slow_lead"]
    slow_out_start = max(0.0, t_goal - lead / f_slow)
    src_slow_start = goal - lead
    src_norm_start = max(0.0, src_slow_start - slow_out_start)
    src_slow_end = min(info["duration"], src_slow_start + (t_slot - slow_out_start) * f_slow)
    src_slow_start = max(src_norm_start, src_slow_start)
    actual_goal = (goal - src_norm_start) if not slow else \
        (src_slow_start - src_norm_start) + lead / f_slow

    f = layout_filter(f"{k}:v", f"lay{k}", info, layout)
    f.append(f"[lay{k}]{grade_filter(style['grade'])},fps={FPS},split=2[n{k}][s{k}]")
    f.append(f"[n{k}]trim={num(src_norm_start)}:{num(src_slow_start)},setpts=PTS-STARTPTS[nv{k}]")
    f.append(f"[s{k}]trim={num(src_slow_start)}:{num(src_slow_end)},"
             f"setpts=(PTS-STARTPTS)/{num(f_slow)},fps={FPS}[sv{k}]")
    f.append(f"[nv{k}][sv{k}]concat=n=2:v=1:a=0,tpad=stop_mode=clone:stop_duration={num(t_slot)},"
             f"trim=0:{num(t_slot)},setpts=PTS-STARTPTS[cv{k}]")

    G = num(actual_goal)
    R, D, Z = num(fx["zoom_rise"]), num(fx["zoom_decay"]), num(fx["zoom_amount"])
    goal_env = f"if(lt(it,{G}-{R}),0,if(lt(it,{G}),(it-({G}-{R}))/{R},exp(-(it-{G})/{D})))"
    zoom = f"1+{Z}*{goal_env}"
    if cut_fx:
        zoom += f"+{num(m['cut_punch'])}*exp(-it/0.12)"
    if beat:
        bt = num(beat)
        ph = num(beat_phase % beat)
        zoom += f"+{num(m['beat_pulse'])}*exp(-mod(it-{ph}+{bt}*1000,{bt})/0.07)*lt(it,{G}-0.3)"
    shake_amt = fx["shake_px"] * 2
    if shake_amt:
        shake = f"{num(shake_amt)}*sin(it*53)*exp(-(it-{G})*{num(fx['shake_decay'])})*gte(it,{G})"
        shake_y = shake.replace("sin(it*53)", "cos(it*41)")
    else:
        shake = shake_y = "0"
    L = num(fx["flash_length"])
    flash = f"{num(fx['flash'])}*max(0,1-(t-{G})/{L})*gte(t,{G})"
    if cut_fx:
        flash += f"+{num(m['cut_flash'])}*max(0,1-t/0.06)"
    sat = f"1+{num(fx['saturation_kick'])}*max(0,1-(t-{G})/({L}*4))*gte(t,{G})"
    f.append(f"[cv{k}]scale={W * 2}:{H * 2}:flags=bicubic,"
             f"zoompan=z='{zoom}':d=1:s={W}x{H}:fps={FPS}"
             f":x='iw/2-iw/zoom/2+{shake}':y='ih/2-ih/zoom/2+{shake_y}',"
             f"eq=brightness='{flash}':saturation='{sat}':eval=frame,format=yuv420p,setsar=1[mv{k}]")

    if info["has_audio"]:
        f.append(f"[{k}:a]aresample={SR},aformat=channel_layouts=stereo,asplit=2[na{k}][sa{k}]")
        f.append(f"[na{k}]atrim={num(src_norm_start)}:{num(src_slow_start)},asetpts=PTS-STARTPTS[naa{k}]")
        if slow:      # slowed part: drop the clip audio, the music carries it
            f.append(f"[sa{k}]anullsink")
            f.append(f"[naa{k}]apad,atrim=0:{num(t_slot)},asetpts=PTS-STARTPTS,"
                     f"afade=t=out:st={num(max(0, slow_out_start - 0.05))}:d=0.05[ma{k}]")
        else:
            f.append(f"[sa{k}]atrim={num(src_slow_start)}:{num(src_slow_end)},asetpts=PTS-STARTPTS[saa{k}]")
            f.append(f"[naa{k}][saa{k}]concat=n=2:v=0:a=1,apad,atrim=0:{num(t_slot)},"
                     f"asetpts=PTS-STARTPTS[ma{k}]")
    else:
        f.append(f"anullsrc=r={SR}:cl=stereo,atrim=0:{num(t_slot)}[ma{k}]")
    used_after = src_slow_end - src_slow_start
    needed_after = (t_slot - slow_out_start) * f_slow
    return f, {"actual_goal": actual_goal, "src_start": src_norm_start,
               "held": max(0.0, needed_after - used_after) if not slow else 0.0}


def audio_mix(clip_label, music_idx, total, opts):
    """[clip_label] + music input -> [aout]."""
    cv, mv = opts.get("clip_volume", 0.5), opts.get("music_volume", 1.0)
    f = [f"[{clip_label}]volume={num(cv)}[ca]"]
    if music_idx is None:
        f.append("[ca]anull[mix]")
    else:
        fo = min(1.5, total / 3)
        f.append(f"[{music_idx}:a]aresample={SR},aformat=channel_layouts=stereo,"
                 f"atrim=0:{num(total)},asetpts=PTS-STARTPTS,volume={num(mv)},"
                 f"afade=t=in:d=0.02,afade=t=out:st={num(total - fo)}:d={num(fo)}[mus]")
        f.append("[ca][mus]amix=inputs=2:duration=longest:normalize=0[mix]")
    f.append(f"[mix]loudnorm=I=-14:TP=-1.5:LRA=11,aresample={SR},atrim=0:{num(total)}[aout]")
    return f


# ------------------------------------------------------------------ planning
def plan_montage(clips, song, opts):
    """clips: [{path, info, goal, slow}], song: beats.analyse() result (+ drop override).

    Each clip gets a slot of N beats; its goal lands on a beat (normally beat 5, moved
    when the clip has too little footage before/after), slot 1's goal on the drop."""
    beats = song["beats"]
    N = int(opts.get("beats_per_clip", 8))
    gb = min(MONTAGE["goal_beat"], N - 1)
    drop_i = song["drop_index"]
    if opts.get("drop") is not None:
        drop_i = min(range(len(beats)), key=lambda i: abs(beats[i] - float(opts["drop"])))
    first = drop_i - gb
    if first < 0:
        first, drop_i = 0, gb
    n = len(clips)
    outro = MONTAGE["outro_beats"]
    if first + N * n + outro >= len(beats):
        raise ValueError(f"The song is too short after the drop for {n} clips at {N} beats each. "
                         "Use fewer clips, fewer beats per clip, or an earlier drop.")
    slots = []
    for k, c in enumerate(clips):
        info, goal = c["info"], float(c["goal"])
        s = first + k * N
        e = s + N + (outro if k == n - 1 else 0)
        t_slot = beats[e] - beats[s]
        k_gb = gb
        if k > 0 and not c.get("slow"):
            # prefer beat `gb`, then later beats, then earlier ones; if none fits fully,
            # take the one that freezes / cuts the least footage
            best = None
            for cand in list(range(gb, e - s)) + list(range(gb - 1, 0, -1)):
                tg = beats[s + cand] - beats[s]
                short_after = max(0.0, (t_slot - tg) - (info["duration"] - goal))
                short_before = max(0.0, tg - goal)
                bad = short_after + short_before
                if bad <= 0.05:
                    best = (0.0, cand)
                    break
                if best is None or bad < best[0]:
                    best = (bad, cand)
            k_gb = best[1]
        t_goal = beats[s + k_gb] - beats[s]
        notes = []
        if t_goal > goal + 0.05:
            notes.append(f"only {goal:.1f}s before the goal, so it lands early")
        if not c.get("slow") and t_slot - t_goal > info["duration"] - goal + 0.05:
            notes.append("clip ends before the cut, last frame is held")
        slots.append({"start": round(beats[s] - beats[first], 3), "length": round(t_slot, 3),
                      "goal_at": round(t_goal, 3), "goal_beat": k_gb + 1, "notes": notes})
    music_start = beats[first]
    total = beats[first + N * n + outro] - music_start
    bt = (beats[-1] - beats[0]) / (len(beats) - 1)
    return {"slots": slots, "music_start": round(music_start, 3), "total": round(total, 3),
            "drop": round(beats[drop_i], 3), "beat": bt}


# ------------------------------------------------------------------ rendering
def _run_ffmpeg(cmd, total, progress, should_cancel, workdir):
    """Run ffmpeg, reporting progress 0..1. Raises Cancelled / RenderError."""
    err_path = os.path.join(workdir, "ffmpeg-errors.txt")
    with open(err_path, "w", encoding="utf-8") as err:
        proc = subprocess.Popen(cmd[:1] + ["-progress", "pipe:1", "-nostats"] + cmd[1:],
                                stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL,
                                text=True, encoding="utf-8", errors="replace", **system.no_window())
        cancelled = threading.Event()

        def watch():
            while proc.poll() is None:
                if should_cancel():
                    cancelled.set()
                    proc.terminate()
                    return
                time.sleep(0.25)

        threading.Thread(target=watch, daemon=True).start()
        for line in proc.stdout:
            if line.startswith(("out_time_us=", "out_time_ms=")):
                try:
                    t = int(line.split("=", 1)[1]) / 1e6
                    progress(max(0.0, min(1.0, t / total)))
                except ValueError:
                    pass
        proc.wait()
    if cancelled.is_set():
        raise Cancelled()
    if proc.returncode != 0:
        with open(err_path, encoding="utf-8", errors="replace") as fh:
            tail = fh.read().strip()[-1500:]
        raise RenderError(f"ffmpeg failed (exit {proc.returncode}): {tail}")
    progress(1.0)


def _encode_args(total, out, quality):
    preset, crf = {"draft": ("veryfast", 24), "high": ("medium", 18)}.get(quality, ("medium", 18))
    return ["-t", num(total), "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
            "-profile:v", "high", "-pix_fmt", "yuv420p", "-r", str(FPS),
            "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", out]


def render_montage(clips, song_path, song, opts, out, progress, should_cancel):
    plan = plan_montage(clips, song, opts)
    style = STYLES[opts.get("style", "rocket-league")]
    layout = opts.get("layout", "zoom")
    inputs, f = [], []
    for k, (c, slot) in enumerate(zip(clips, plan["slots"])):
        inputs += ["-i", c["path"]]
        sf, _ = segment_filters(k, c["info"], float(c["goal"]), slot["length"], slot["goal_at"],
                                style, layout, slow=bool(c.get("slow")), beat=plan["beat"],
                                beat_phase=0.0, cut_fx=True)
        f += sf
    n = len(clips)
    f.append("".join(f"[mv{k}][ma{k}]" for k in range(n)) + f"concat=n={n}:v=1:a=1[vout][clipa]")
    inputs += ["-ss", num(plan["music_start"]), "-i", song_path]
    f += audio_mix("clipa", n, plan["total"], opts)
    return _render(inputs, f, plan["total"], out, opts, progress, should_cancel), plan


def render_single(clip, song_path, song, opts, out, progress, should_cancel):
    """One clip as its own Short: full clip, goal effects, the song's drop on the goal."""
    style = STYLES[opts.get("style", "rocket-league")]
    info, goal = clip["info"], float(clip["goal"])
    total = info["duration"]
    inputs = ["-i", clip["path"]]
    music_idx, beat, phase = None, None, 0.0
    if song_path and song:
        drop = float(opts["drop"]) if opts.get("drop") is not None else song["drop"]
        music_start = max(0.0, drop - goal)
        beats_ = song["beats"]
        beat = (beats_[-1] - beats_[0]) / (len(beats_) - 1)
        phase = (drop - music_start)            # output time of the drop beat
        inputs += ["-ss", num(music_start), "-i", song_path]
        music_idx = 1
    sf, _ = segment_filters(0, info, goal, total, goal, style, opts.get("layout", "zoom"),
                            beat=beat, beat_phase=phase, cut_fx=False)
    f = sf + ["[mv0]null[vout]"] + audio_mix("ma0", music_idx, total, opts)
    return _render(inputs, f, total, out, opts, progress, should_cancel)


ENHANCE = {"denoise": "hqdn3d=1.5:1.5:4:4"}     # light cleanup of stream/Twitch compression


def render_enhanced(clip, opts, out, progress, should_cancel):
    """The whole clip, just made to look and sound better: compression noise cleaned up,
    the look's colour grade and sharpening, 1080x1920 at 60 fps, audio levelled to -14 LUFS.
    No cuts, zooms, flashes or music."""
    style = STYLES[opts.get("style", "rocket-league")]
    info = clip["info"]
    total = info["duration"]
    f = layout_filter("0:v", "lay", info, opts.get("layout", "zoom"))
    f.append(f"[lay]{ENHANCE['denoise']},{grade_filter(style['grade'])},fps={FPS},"
             f"format=yuv420p,setsar=1[vout]")
    if info["has_audio"]:
        f.append(f"[0:a]aresample={SR},aformat=channel_layouts=stereo,"
                 f"loudnorm=I=-14:TP=-1.5:LRA=11,aresample={SR},atrim=0:{num(total)}[aout]")
    else:
        f.append(f"anullsrc=r={SR}:cl=stereo,atrim=0:{num(total)}[aout]")
    return _render(["-i", clip["path"]], f, total, out, opts, progress, should_cancel)


def _render(inputs, graph, total, out, opts, progress, should_cancel):
    work = tempfile.mkdtemp(prefix="render-", dir=_work_root())
    tmp_out = out + ".partial.mp4"
    try:
        cmd = ([system.tool("ffmpeg"), "-y", "-hide_banner", "-v", "error"] + inputs +
               ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]"] +
               _encode_args(total, tmp_out, opts.get("quality", "high")))
        _run_ffmpeg(cmd, total, progress, should_cancel, work)
        os.replace(tmp_out, out)
        return out
    finally:
        shutil.rmtree(work, ignore_errors=True)
        if os.path.exists(tmp_out):
            try:
                os.remove(tmp_out)
            except OSError:
                pass


def _work_root():
    p = os.path.join(system.data_dir(), "work")
    os.makedirs(p, exist_ok=True)
    return p


def safe_name(name, default="Montage"):
    keep = "".join(ch for ch in (name or "") if ch not in '<>:"/\\|?*' and ord(ch) >= 32).strip(" .")
    return keep or default


def unique_path(folder, stem, ext=".mp4"):
    p = os.path.join(folder, stem + ext)
    i = 2
    while os.path.exists(p):
        p = os.path.join(folder, f"{stem} ({i}){ext}")
        i += 1
    return p


def media_duration(path):
    try:
        return probe(path)["duration"]
    except Exception:  # noqa: BLE001
        return None


def fmt_time(s):
    s = max(0, int(math.floor(s)))
    return f"{s // 60}:{s % 60:02d}"
