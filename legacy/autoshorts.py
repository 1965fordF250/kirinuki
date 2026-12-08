#!/usr/bin/env python3
"""auto-shorts: turn gaming clips into ready-to-post vertical YouTube Shorts.

Usage examples:
  python3 autoshorts.py                         # every clip in test-clips/
  python3 autoshorts.py clips/goal.mp4 --goal 7.4
  python3 autoshorts.py --layout fit --captions --music none
  python3 autoshorts.py --style clean           # other games: grade only, no goal FX

Needs ffmpeg + ffprobe on PATH. Captions additionally need faster-whisper
(see README.md).
"""

import argparse
import array
import json
import math
import random
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".flv", ".avi"}
AUDIO_EXTS = {".mp3", ".wav", ".m4a", ".aac", ".ogg", ".flac"}
SR = 48000


# ---------------------------------------------------------------- helpers

def die(msg):
    print(f"error: {msg}", file=sys.stderr)
    sys.exit(1)


def num(x):
    """Format a float for an ffmpeg expression."""
    return f"{x:.4f}".rstrip("0").rstrip(".") if x != int(x) else str(int(x))


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, **kw)


def probe(path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries",
         "stream=codec_type,width,height,r_frame_rate:format=duration",
         "-of", "json", str(path)],
        check=True, capture_output=True, text=True).stdout
    data = json.loads(out)
    info = {"duration": float(data["format"]["duration"]), "has_audio": False}
    for s in data["streams"]:
        if s["codec_type"] == "video" and "width" not in info:
            info["width"], info["height"] = s["width"], s["height"]
        elif s["codec_type"] == "audio":
            info["has_audio"] = True
    if "width" not in info:
        die(f"{path.name}: no video stream")
    return info


# ---------------------------------------------------------------- goal detection

def detect_goal(path, duration):
    """Find the biggest sudden jump in loudness (goal explosion / hype moment).

    Returns (seconds, confidence 0-1). Audio is mixed (game + mic), so this is
    a best guess: override with --goal or goals.json when it picks wrong.
    """
    rate, win = 8000, 0.05
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1",
         "-ar", str(rate), "-f", "s16le", "-"],
        check=True, capture_output=True).stdout
    samples = array.array("h", raw)
    n = int(rate * win)
    env = []
    for i in range(0, len(samples) - n, n):
        chunk = samples[i:i + n]
        rms = math.sqrt(sum(s * s for s in chunk) / n) + 1e-6
        env.append(20 * math.log10(rms / 32768))
    if len(env) < 20:
        return duration * 0.5, 0.0

    before, after = 10, 4           # 0.5 s look-back, 0.2 s look-ahead
    start = max(before, int(0.6 / win))
    end = len(env) - after - int(0.3 / win)
    if end <= start:
        return duration * 0.5, 0.0
    jump, loud = {}, {}
    for i in range(start, end):
        pre = sum(env[i - before:i]) / before
        loud[i] = sum(env[i:i + after]) / after
        jump[i] = loud[i] - pre

    def score(i):
        return jump[i] + 0.15 * loud[i]   # favour jumps that end loud

    best_i = max(jump, key=score)
    # Replays repeat the goal explosion later in the clip, so take the
    # earliest jump that is nearly as strong and nearly as loud as the best.
    peaks = [i for i in jump
             if jump[i] == max(jump[k] for k in range(max(start, i - 10), min(end, i + 11)))]
    hold = int(1.5 / win)

    def sustain(i):   # goals stay loud (explosion + reaction); demos are short spikes
        seg = env[i:i + hold]
        return sum(seg) / len(seg)

    for i in sorted(peaks):
        if (jump[i] >= 0.7 * jump[best_i] and loud[i] >= loud[best_i] - 6
                and sustain(i) >= sustain(best_i) - 2):
            best_i = i
            break
    conf = max(0.0, min(1.0, (score(best_i) - 3) / 15))
    return best_i * win, conf


# ---------------------------------------------------------------- timeline

class Timeline:
    """Maps source time to output time when a slow-mo section is inserted."""

    def __init__(self, duration, goal=None, fx=None):
        self.duration = duration
        self.slow = None
        if fx and fx.get("enabled") and goal is not None:
            s0 = max(0.0, goal - fx["slow_before"])
            s1 = min(duration, goal + fx["slow_after"])
            if s1 - s0 > 0.2:
                self.slow = (s0, s1, fx["slowmo_factor"])

    def map(self, t):
        if not self.slow:
            return t
        s0, s1, f = self.slow
        if t <= s0:
            return t
        if t <= s1:
            return s0 + (t - s0) / f
        return s0 + (s1 - s0) / f + (t - s1)

    @property
    def total(self):
        return self.map(self.duration)

    def segments(self):
        """[(start, end, speed_factor)] in source time."""
        if not self.slow:
            return [(0.0, self.duration, 1.0)]
        s0, s1, f = self.slow
        segs = []
        if s0 > 0.05:
            segs.append((0.0, s0, 1.0))
        segs.append((s0, s1, f))
        if self.duration - s1 > 0.05:
            segs.append((s1, self.duration, 1.0))
        return segs


# ---------------------------------------------------------------- filters

def layout_filter(info, layout, W, H):
    """Source video [0:v] -> [lay] at W x H."""
    w, h = info["width"], info["height"]
    vertical = w / h < 0.75
    fill = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1"
    if vertical or layout == "zoom":
        return f"[0:v]{fill}[lay]"
    # fit: full frame in the middle over a blurred, darkened fill of itself
    return (f"[0:v]split=2[bgsrc][fgsrc];"
            f"[bgsrc]{fill},gblur=sigma=40,eq=brightness=-0.12:saturation=1.2[bg];"
            f"[fgsrc]scale={W}:-2,setsar=1[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2[lay]")


def grade_filter(g):
    parts = [f"eq=contrast={num(g['contrast'])}:saturation={num(g['saturation'])}"
             f":brightness={num(g['brightness'])}:gamma={num(g['gamma'])}"]
    if g.get("s_curve"):
        parts.append("curves=master='0/0 0.25/0.19 0.5/0.5 0.75/0.83 1/1'")
    to = g.get("teal_orange", 0)
    if to:
        parts.append(f"colorbalance=rs={num(-to)}:bs={num(to * 1.3)}"
                     f":rh={num(to)}:bh={num(-to * 0.8)}")
    if g.get("sharpen"):
        parts.append(f"unsharp=5:5:{num(g['sharpen'])}")
    if g.get("vignette"):
        parts.append("vignette=angle=PI/5")
    return ",".join(parts)


def goal_fx_filters(fx, g_out, W, H, fps):
    """Zoom punch + shake (zoompan) and flash/saturation kick (eq), in output time."""
    G, R, D = num(g_out), num(fx["zoom_rise"]), num(fx["zoom_decay"])
    A = num(fx["zoom_amount"])
    # 0 before the rise, ramps to 1 at the goal, then decays exponentially
    env = f"if(lt(it,{G}-{R}),0,if(lt(it,{G}),(it-({G}-{R}))/{R},exp(-(it-{G})/{D})))"
    zoom = f"1+{A}*{env}"
    shake = (f"{num(fx['shake_px'] * 2)}*sin(it*53)*exp(-(it-{G})*{num(fx['shake_decay'])})"
             f"*gte(it,{G})")
    shake_y = shake.replace("sin(it*53)", "cos(it*41)")
    zp = (f"scale={W * 2}:{H * 2}:flags=bicubic,"
          f"zoompan=z='{zoom}':d=1:s={W}x{H}:fps={fps}"
          f":x='iw/2-iw/zoom/2+{shake}':y='ih/2-ih/zoom/2+{shake_y}'")
    L = num(fx["flash_length"])
    pulse = f"max(0,1-(t-{G})/{L})*gte(t,{G})"
    sat_pulse = f"max(0,1-(t-{G})/({L}*4))*gte(t,{G})"
    flash = (f"eq=brightness='{num(fx['flash'])}*{pulse}'"
             f":saturation='1+{num(fx['saturation_kick'])}*{sat_pulse}':eval=frame")
    return zp + "," + flash


# ---------------------------------------------------------------- music

def pick_music(choice, rng):
    if choice in (None, "none", "off"):
        return None, 0.0
    music_dir = ROOT / "music"
    if choice == "random":
        tracks = sorted(p for p in music_dir.glob("*") if p.suffix.lower() in AUDIO_EXTS)
        if not tracks:
            print("   (no tracks in music/, rendering without music)")
            return None, 0.0
        track = rng.choice(tracks)
    else:
        track = Path(choice)
        if not track.exists():
            track = music_dir / choice
        if not track.exists():
            die(f"music file not found: {choice}")
        track = track.resolve()
    drops = {}
    manifest = music_dir / "tracks.json"
    if manifest.exists():
        drops = json.loads(manifest.read_text())
    drop = float(drops.get(track.name, {}).get("drop", 0.0))
    return track, drop


# ---------------------------------------------------------------- captions

def transcribe(clip, c):
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        die("captions need the captions setup (see README), then run with  "
            ".venv/bin/python autoshorts.py ...")
    print(f"   transcribing ({c['model']} model)...")
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(clip), "-vn", "-ac", "1",
                          "-ar", "16000", "-f", "f32le", "-"],
                         check=True, capture_output=True).stdout
    audio = np.frombuffer(raw, dtype=np.float32)
    model = WhisperModel(c["model"], device="auto", compute_type="int8")
    segments, _ = model.transcribe(audio, language=c.get("language"),
                                   word_timestamps=True, vad_filter=True)
    return [w for seg in segments for w in (seg.words or []) if w.word.strip()]


def render_caption(words, hi, c, W, out_path):
    """Draw one caption line (highlighted word bigger + coloured) as a transparent PNG."""
    from PIL import Image, ImageDraw, ImageFont
    size = c["font_size"]
    while True:
        base = ImageFont.truetype(c["font"], size)
        big = ImageFont.truetype(c["font"], int(size * 1.15))
        fonts = [big if i == hi else base for i in range(len(words))]
        space = base.getlength(" ")
        widths = [f.getlength(w) for f, w in zip(fonts, words)]
        total = sum(widths) + space * (len(words) - 1)
        if total <= W - 80 or size < 40:
            break
        size -= 6
    stroke = c["outline"]
    Hs = int(size * 1.15 * 1.6) + stroke * 2
    img = Image.new("RGBA", (W, Hs), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x = (W - total) / 2
    baseline = Hs * 0.72
    for i, (w, f, wd) in enumerate(zip(words, fonts, widths)):
        color = c["highlight_color"] if i == hi else c["color"]
        d.text((x + 5, baseline + 7), w, font=f, anchor="ls", fill=(0, 0, 0, 150),
               stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
        d.text((x, baseline), w, font=f, anchor="ls", fill=color,
               stroke_width=stroke, stroke_fill="black")
        x += wd + space
    img.save(out_path)
    return Hs


def make_captions(clip, timeline, cfg, work):
    """Returns (ffconcat path, strip height) for a caption overlay stream, or None."""
    c = cfg["captions"]
    W = cfg["output"]["width"]
    words = transcribe(clip, c)
    if not words:
        print("   no speech found, skipping captions")
        return None
    from PIL import Image

    events = []   # (start, end, png)
    per = max(1, int(c["words_per_line"]))
    strip_h = 0
    for i in range(0, len(words), per):
        group = words[i:i + per]
        texts = [w.word.strip() for w in group]
        texts = [t.upper() for t in texts] if c.get("uppercase") else texts
        for j, w in enumerate(group):
            start = timeline.map(w.start)
            end = timeline.map(group[j + 1].start if j + 1 < len(group) else w.end + 0.15)
            png = work / f"cap_{i + j:04d}.png"
            strip_h = max(strip_h, render_caption(texts, j, c, W, png))
            events.append([start, end, png])

    # every caption image must be the same size for the overlay stream
    for ev in events:
        im = Image.open(ev[2])
        if im.height != strip_h:
            canvas = Image.new("RGBA", (W, strip_h), (0, 0, 0, 0))
            canvas.paste(im, (0, (strip_h - im.height) // 2))
            canvas.save(ev[2])
    blank = work / "blank.png"
    Image.new("RGBA", (W, strip_h), (0, 0, 0, 0)).save(blank)

    lines = ["ffconcat version 1.0"]
    t = 0.0
    events.sort(key=lambda e: e[0])
    for k, (s, e, png) in enumerate(events):
        if k + 1 < len(events):
            e = min(e, events[k + 1][0])
        if s > t + 0.01:
            lines += [f"file '{blank.name}'", f"duration {s - t:.3f}"]
            t = s
        if e - t < 0.02:
            continue
        lines += [f"file '{png.name}'", f"duration {e - t:.3f}"]
        t = e
    lines += [f"file '{blank.name}'", f"duration {max(0.1, timeline.total - t):.3f}",
              f"file '{blank.name}'"]
    listing = work / "captions.ffconcat"
    listing.write_text("\n".join(lines) + "\n")
    print(f"   {len(words)} words captioned")
    return listing, strip_h


# ---------------------------------------------------------------- build

def build(clip, args, cfg, goals, rng):
    info = probe(clip)
    style = cfg["styles"][args.style]
    fx = style.get("goal_fx", {})
    O = cfg["output"]
    W, H, fps = O["width"], O["height"], O["fps"]

    goal, how = None, ""
    if fx.get("enabled") and not args.no_goal_fx:
        if args.goal is not None:
            goal, how = args.goal, "from --goal"
        elif str(clip) in goals:
            goal, how = float(goals[str(clip)]), "from goals.json"
        elif info["has_audio"]:
            goal, conf = detect_goal(clip, info["duration"])
            # the loudness jump is usually the reaction; the goal is just before it
            goal -= fx.get("reaction_lag", 0.0)
            how = f"auto-detected, confidence {conf:.0%}"
        else:
            goal, how = info["duration"] * 0.5, "no audio: guessed middle"
        goal = min(max(goal, 0.0), info["duration"])
    tl = Timeline(info["duration"], goal, fx if goal is not None else None)

    shape = "vertical" if info["width"] / info["height"] < 0.75 else f"landscape ({args.layout})"
    print(f"-> {clip.name}: {info['width']}x{info['height']} {shape}, "
          f"{info['duration']:.1f}s -> {tl.total:.1f}s")
    if goal is not None:
        print(f"   goal at {goal:.2f}s ({how})")

    work = Path(tempfile.mkdtemp(prefix="autoshorts-"))
    try:
        inputs = ["-i", str(clip)]
        audio_in = "0:a"
        if not info["has_audio"]:
            inputs += ["-f", "lavfi", "-t", num(info["duration"]),
                       "-i", f"anullsrc=r={SR}:cl=stereo"]
            audio_in = "1:a"
        music, drop = pick_music(args.music, rng)
        music_idx = None
        if music:
            offset = max(0.0, drop - tl.map(goal)) if (drop and goal is not None) else 0.0
            music_idx = len([x for x in inputs if x == "-i"])
            inputs += ["-stream_loop", "-1", "-ss", num(offset), "-i", str(music)]
            print(f"   music: {music.name}" + (f" (drop lined up with goal)" if offset else ""))

        f = [layout_filter(info, args.layout, W, H)]
        f.append(f"[lay]{grade_filter(style['grade'])},fps={fps}[graded]")
        f.append(f"[{audio_in}]aresample={SR},aformat=channel_layouts=stereo[araw]")

        segs = tl.segments()
        n = len(segs)
        f.append(f"[graded]split={n}" + "".join(f"[v{i}]" for i in range(n)))
        f.append(f"[araw]asplit={n}" + "".join(f"[a{i}]" for i in range(n)))
        concat_in = ""
        for i, (s, e, speed) in enumerate(segs):
            v = f"[v{i}]trim={num(s)}:{num(e)},setpts=(PTS-STARTPTS)/{num(speed)}"
            if speed != 1.0 and fx.get("smooth_slowmo"):
                v += f",minterpolate=fps={fps}:mi_mode=mci"
            f.append(v + f",fps={fps}[sv{i}]")
            a = f"[a{i}]atrim={num(s)}:{num(e)},asetpts=PTS-STARTPTS"
            if speed != 1.0:
                if fx.get("pitch_drop_audio", True):
                    a += f",asetrate={int(SR * speed)},aresample={SR}"
                else:
                    a += f",atempo={num(max(0.5, speed))}"
            f.append(a + f"[sa{i}]")
            concat_in += f"[sv{i}][sa{i}]"
        f.append(f"{concat_in}concat=n={n}:v=1:a=1[cv][ca]")

        vchain = "[cv]"
        if goal is not None:
            vchain += goal_fx_filters(fx, tl.map(goal), W, H, fps) + ","
        else:
            vchain += "null,"

        want_captions = args.captions if args.captions is not None else cfg["defaults"]["captions"]
        caps = make_captions(clip, tl, cfg, work) if want_captions else None
        if caps:
            listing, strip_h = caps
            cap_idx = len([x for x in inputs if x == "-i"])
            inputs += ["-f", "concat", "-safe", "0", "-i", str(listing)]
            y = cfg["captions"]["y_position"] - strip_h // 2
            f.append(vchain + "format=yuv420p[fxv]")
            f.append(f"[{cap_idx}:v]format=rgba,fps={fps}[capv]")
            f.append(f"[fxv][capv]overlay=0:{y}:eof_action=pass:format=auto,"
                     f"format=yuv420p[vout]")
        else:
            f.append(vchain + "format=yuv420p[vout]")

        A = cfg["audio"]
        f.append(f"[ca]volume={num(A['clip_volume'])}[clipa]")
        if music_idx is not None:
            T = tl.total
            fo = min(A["music_fade_out"], T / 3)
            f.append(f"[{music_idx}:a]aresample={SR},aformat=channel_layouts=stereo,"
                     f"atrim=0:{num(T)},asetpts=PTS-STARTPTS,volume={num(A['music_volume'])},"
                     f"afade=t=in:d={num(A['music_fade_in'])},"
                     f"afade=t=out:st={num(T - fo)}:d={num(fo)}[mus]")
            f.append("[clipa][mus]amix=inputs=2:duration=first:normalize=0[mix]")
            last = "[mix]"
        else:
            last = "[clipa]"
        f.append(f"{last}loudnorm=I={O['loudness_lufs']}:TP=-1.5:LRA=11,"
                 f"aresample={SR}[aout]")

        graph = ";".join(f)
        out = args.out / f"{clip.stem}_short.mp4"
        preset, crf = ("veryfast", O["crf"] + 4) if args.preview else (O["preset"], O["crf"])
        cmd = (["ffmpeg", "-y", "-hide_banner", "-v", "error", "-stats"] + inputs +
               ["-filter_complex", graph, "-map", "[vout]", "-map", "[aout]",
                "-t", num(tl.total),
                "-c:v", "libx264", "-preset", preset, "-crf", str(crf),
                "-profile:v", "high", "-r", str(fps),
                "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart",
                str(out.resolve())])
        if args.dry_run:
            print("\n" + graph + "\n")
            return
        run(cmd, cwd=work)
        print(f"   saved {out.relative_to(ROOT) if out.is_relative_to(ROOT) else out}")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main():
    cfg = json.loads((ROOT / "config.json").read_text())
    d = cfg["defaults"]
    p = argparse.ArgumentParser(description="Turn gaming clips into YouTube Shorts.")
    p.add_argument("inputs", nargs="*", type=Path,
                   help="clips or folders (default: test-clips/)")
    p.add_argument("--out", type=Path, default=ROOT / "output")
    p.add_argument("--style", default=d["style"], choices=sorted(cfg["styles"]))
    p.add_argument("--layout", default=d["layout"], choices=["zoom", "fit"],
                   help="how 16:9 clips become 9:16 (vertical clips are untouched)")
    cap = p.add_mutually_exclusive_group()
    cap.add_argument("--captions", dest="captions", action="store_true", default=None)
    cap.add_argument("--no-captions", dest="captions", action="store_false")
    p.add_argument("--music", default=d["music"],
                   help="'random' (from music/), 'none', or a file name/path")
    p.add_argument("--goal", type=float, help="goal time in seconds (single clip)")
    p.add_argument("--no-goal-fx", action="store_true", help="skip slow-mo/zoom/flash")
    p.add_argument("--preview", action="store_true", help="fast, lower-quality render")
    p.add_argument("--dry-run", action="store_true", help="print the ffmpeg graph only")
    p.add_argument("--detect", action="store_true",
                   help="only detect goal times and write them to goals.json for review")
    p.add_argument("--seed", type=int, help="fix the random music pick")
    args = p.parse_args()

    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            die(f"{tool} not found. Install it with:  brew install ffmpeg")

    inputs = args.inputs or [ROOT / "test-clips"]
    clips = []
    for item in inputs:
        if item.is_dir():
            clips += sorted((c for c in item.rglob("*") if c.suffix.lower() in VIDEO_EXTS),
                           key=lambda c: (str(c.parent), int(c.stem) if c.stem.isdigit() else 1e9, c.stem))
        elif item.exists():
            clips.append(item)
        else:
            die(f"not found: {item}")
    clips = [c.resolve() for c in clips]
    if not clips:
        die("no clips found (put videos in test-clips/ or pass paths)")
    if args.goal is not None and len(clips) > 1:
        die("--goal only works with one clip; use goals.json for batches")

    # goals.json sits next to the clips: {"clip.mp4": 7.4, ...}
    goals = {}
    for folder in {c.parent for c in clips}:
        gj = folder / "goals.json"
        if gj.exists():
            for name, t in json.loads(gj.read_text()).items():
                goals[str(folder / name)] = t

    if args.detect:
        fx = cfg["styles"][args.style].get("goal_fx", {})
        by_folder = {}
        for clip in clips:
            if str(clip) in goals:
                t, how = goals[str(clip)], "kept"
            else:
                info = probe(clip)
                t, conf = detect_goal(clip, info["duration"])
                t = round(max(0.0, t - fx.get("reaction_lag", 0.0)), 2)
                how = f"detected, confidence {conf:.0%}"
            by_folder.setdefault(clip.parent, {})[clip.name] = t
            print(f"{clip.name:>12}  {t:6.2f}s  ({how})")
        for folder, entries in by_folder.items():
            gj = folder / "goals.json"
            existing = json.loads(gj.read_text()) if gj.exists() else {}
            existing.update(entries)
            gj.write_text(json.dumps(existing, indent=2) + "\n")
            print(f"wrote {gj}")
        print("Edit any wrong times in goals.json, then run without --detect.")
        return

    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    rng = random.Random(args.seed)
    failed = []
    for clip in clips:
        try:
            build(clip.resolve(), args, cfg, goals, rng)
        except subprocess.CalledProcessError as e:
            print(f"   FAILED ({e.returncode})", file=sys.stderr)
            failed.append(clip.name)
    if failed:
        die(f"{len(failed)} clip(s) failed: {', '.join(failed)}")


if __name__ == "__main__":
    main()
