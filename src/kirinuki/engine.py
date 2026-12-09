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
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import system

SR = 48000
W, H, FPS = 1080, 1920, 60


class Canvas:
    """Output size: full 1080x1920 at 60 fps, or a small, fast one for previews."""

    def __init__(self, w=W, h=H, fps=FPS):
        self.w, self.h, self.fps = w, h, fps
        self.s = w / W                       # scale for text sizes and pixel amounts


FULL = Canvas()
PREVIEW = Canvas(540, 960, 30)


def canvas(opts):
    return PREVIEW if opts.get("preview") else FULL


def _look(contrast, saturation, gamma=1.0, brightness=0.0, s_curve=False, teal_orange=0.0, sharpen=0.5,
          vignette=False, grain=0, zoom=0.2, flash=0.5, shake=10, extra=""):
    return {"grade": {"contrast": contrast, "saturation": saturation, "brightness": brightness, "gamma": gamma,
                      "s_curve": s_curve, "teal_orange": teal_orange, "sharpen": sharpen,
                      "vignette": vignette, "grain": grain, "extra": extra},
            "fx": {"zoom_amount": zoom, "zoom_rise": 0.1, "zoom_decay": 0.8 if zoom >= 0.2 else 0.6,
                   "flash": flash, "flash_length": 0.08 if flash >= 0.5 else 0.06, "shake_px": shake,
                   "shake_decay": 5.0, "saturation_kick": round(min(0.6, flash * 0.7), 2)}}


STYLES = {
    "rocket-league": {"label": "Rocket League", **_look(1.25, 1.6, 1.08, s_curve=True, teal_orange=0.06,
                                                         sharpen=0.8, vignette=True, zoom=0.25, flash=0.7, shake=18)},
    "valorant": {"label": "Valorant", **_look(1.22, 1.35, 1.04, s_curve=True, teal_orange=0.1, sharpen=0.7,
                                               vignette=True, zoom=0.2, flash=0.6, shake=14,
                                               extra="colorbalance=rm=0.06:gm=-0.02:bm=-0.03")},
    "fortnite": {"label": "Fortnite", **_look(1.12, 1.75, 1.0, brightness=0.02, sharpen=0.6,
                                               zoom=0.22, flash=0.6, shake=12)},
    "cinematic": {"label": "Cinematic", **_look(1.15, 0.92, 1.02, s_curve=True, teal_orange=0.12,
                                                 sharpen=0.3, vignette=True, grain=6, zoom=0.1, flash=0.2, shake=0)},
    "vhs": {"label": "VHS", **_look(1.1, 1.25, 1.0, sharpen=0.0, grain=14, zoom=0.15, flash=0.5, shake=10,
                                     extra="gblur=sigma=0.7,rgbashift=rh=3:bh=-3,"
                                           "drawgrid=w=iw:h=4:t=1:c=black@0.22")},
    "tactical": {"label": "Tactical", **_look(1.2, 1.12, 1.0, s_curve=True, teal_orange=0.05, sharpen=0.8,
                                               zoom=0.16, flash=0.45, shake=8,
                                               extra="colorbalance=rs=-0.03:bs=0.04:rm=-0.02:bm=0.03")},
    "gritty": {"label": "Gritty", **_look(1.3, 0.95, 0.98, s_curve=True, teal_orange=0.14, sharpen=0.7,
                                         vignette=True, grain=5, zoom=0.2, flash=0.55, shake=16)},
    "clean": {"label": "Clean", **_look(1.08, 1.15, 1.0, sharpen=0.4, zoom=0.12, flash=0.35, shake=0)},
}

# The knobs a user can set on their own look (UI sliders), with their allowed ranges.
LOOK_KNOBS = {"contrast": (0.8, 1.6), "saturation": (0.0, 2.2), "brightness": (-0.15, 0.15),
              "warmth": (-0.2, 0.2), "sharpen": (0.0, 1.5), "grain": (0, 30),
              "zoom": (0.0, 0.4), "flash": (0.0, 1.0), "shake": (0, 30)}


def custom_look(knobs, base="clean"):
    """A user look from slider values (see LOOK_KNOBS), on top of a preset's extras."""
    k = {}
    for name, (lo, hi) in LOOK_KNOBS.items():
        try:
            k[name] = max(lo, min(hi, float(knobs.get(name, 0 if name in ("brightness", "warmth", "grain") else 1))))
        except (TypeError, ValueError):
            k[name] = lo
    b = STYLES.get(base, STYLES["clean"])["grade"]
    look = _look(k["contrast"], k["saturation"], b["gamma"], brightness=k["brightness"],
                 s_curve=b["s_curve"], teal_orange=k["warmth"], sharpen=k["sharpen"],
                 vignette=bool(knobs.get("vignette")), grain=int(k["grain"]), zoom=k["zoom"],
                 flash=k["flash"], shake=int(k["shake"]), extra=b.get("extra", ""))
    return look


def look_of(opts):
    return opts.get("look") or STYLES[opts.get("style", "rocket-league")]


# Where each app's buttons and captions cover the video, in pixels at 1080x1920.
SAFE = {
    "shorts": {"label": "YouTube Shorts", "top": 150, "bottom": 380, "left": 60, "right": 150, "max_len": 180},
    "tiktok": {"label": "TikTok", "top": 170, "bottom": 430, "left": 60, "right": 170, "max_len": 600},
    "reels": {"label": "Instagram Reels", "top": 130, "bottom": 400, "left": 60, "right": 150, "max_len": 180},
}
SAFE["all"] = {"label": "All three", "max_len": 180,
               **{k: max(v[k] for v in SAFE.values()) for k in ("top", "bottom", "left", "right")}}

MONTAGE = {"goal_beat": 4, "outro_beats": 2, "slowmo_factor": 0.45, "slow_lead": 0.2,
           "cut_punch": 0.12, "cut_flash": 0.25, "beat_pulse": 0.03}
REACTION_LAG = 0.3          # the loudness jump is usually the cheer; the goal is just before


class RenderError(Exception):
    def __init__(self, msg, raw=""):
        super().__init__(msg)
        self.raw = raw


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
            try:
                a, b = (s.get("r_frame_rate") or "0/1").split("/")
                info["fps"] = round(float(a) / float(b), 2) if float(b) else None
            except (ValueError, ZeroDivisionError):
                info["fps"] = None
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
def layout_filter(src, dst, info, layout, cv=FULL):
    w, h = cv.w, cv.h
    fill = f"scale={w}:{h}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{h},setsar=1"
    if info["vertical"] or layout == "zoom":
        return [f"[{src}]{fill}[{dst}]"]
    return [f"[{src}]split=2[{dst}b0][{dst}f0]",
            f"[{dst}b0]{fill},gblur=sigma={num(40 * cv.s)},eq=brightness=-0.12:saturation=1.2[{dst}b]",
            f"[{dst}f0]scale={w}:-2:flags=lanczos,setsar=1[{dst}f]",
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
    if g.get("extra"):
        parts.append(g["extra"])
    if g.get("grain"):
        parts.append(f"noise=alls={int(g['grain'])}:allf=t+u")
    return ",".join(parts)


RAMP = {"speed": 1.6, "src": 1.6}          # speed ramp: 1.6 s of footage at 1.6x into the slow-mo
PUNCH = {"amount": 0.22, "rise": 0.45, "hold": 1.1, "decay": 0.35}
FACECAM = {"size": 0.25, "zoom": 0.35}      # defaults: webcam strip height (share of the frame), game zoom
FACECAM_SIZE = (0.15, 0.45)


def facecam_setup(opts):
    """The facecam layout settings from the render options: {"box", "size", "zoom"}, or None.
    size: the webcam strip's height as a share of the frame. zoom: 0 shows the whole game screen
    (blurred above and below), 1 fills the game area (cutting off the sides)."""
    box = opts.get("facecam")
    if not box:
        return None
    size = float(opts.get("facecam_size") if opts.get("facecam_size") is not None else FACECAM["size"])
    zoom = float(opts.get("game_zoom") if opts.get("game_zoom") is not None else FACECAM["zoom"])
    return {"box": list(box), "size": max(FACECAM_SIZE[0], min(FACECAM_SIZE[1], size)),
            "zoom": max(0.0, min(1.0, zoom))}


def facecam_geometry(fc, info, cv=FULL):
    """Pixel sizes of the facecam layout: cam strip height, game area height, and the game
    picture's scaled width and height inside its area (centred, cropped to the area)."""
    ch = int(round(fc["size"] * cv.h / 2)) * 2
    gh = cv.h - ch
    ar = info["width"] / max(1, info["height"])
    fill_w = max(cv.w, gh * ar)
    gw = cv.w + fc["zoom"] * (fill_w - cv.w)
    gw = int(round(gw / 2)) * 2
    return ch, gh, gw, int(round(gw / ar / 2)) * 2


def compose_filters(src, dst, info, layout, grade, cv=FULL, facecam=None, effects=None):
    """[src] (timed, full source frames) -> [dst] at cv.w x cv.h: the 16:9 layout, the colour grade
    and the effects (a zoompan + eq string builder, called with the size of the part it moves).
    With the facecam layout the webcam box is put on top, still, and only the game part moves."""
    w, h = cv.w, cv.h
    f = []
    if layout == "facecam" and facecam and not info["vertical"]:
        if isinstance(facecam, (list, tuple)):
            facecam = facecam_setup({"facecam": facecam})
        x, y, bw, bh = facecam["box"]
        ch, gh, gw, gsh = facecam_geometry(facecam, info, cv)
        f.append(f"[{src}]split=3[{dst}g0][{dst}b0][{dst}c0]")
        f.append(f"[{dst}c0]crop=iw*{num(bw)}:ih*{num(bh)}:iw*{num(x)}:ih*{num(y)},"
                 f"scale={w}:{ch}:force_original_aspect_ratio=increase:flags=lanczos,crop={w}:{ch},setsar=1,"
                 f"{grade}[{dst}c]")
        f.append(f"[{dst}b0]scale={w}:{gh}:force_original_aspect_ratio=increase:flags=fast_bilinear,crop={w}:{gh},"
                 f"gblur=sigma={num(40 * cv.s)},eq=brightness=-0.12:saturation=1.2,setsar=1[{dst}bg]")
        f.append(f"[{dst}g0]scale={gw}:{gsh}:flags=lanczos,crop={min(gw, w)}:{min(gsh, gh)},setsar=1[{dst}gp]")
        f.append(f"[{dst}bg][{dst}gp]overlay=(W-w)/2:(H-h)/2,{grade}[{dst}g1]")
        f.append(f"[{dst}g1]{effects(w, gh) if effects else 'null'}[{dst}g]")
        f.append(f"[{dst}c][{dst}g]vstack=inputs=2,format=yuv420p,setsar=1[{dst}]")
        return f
    lay = layout if layout in ("zoom", "fit") else "zoom"
    f += layout_filter(src, f"{dst}l", info, lay, cv)
    f.append(f"[{dst}l]{grade}" + (f",{effects(w, h)}" if effects else "") + f",format=yuv420p,setsar=1[{dst}]")
    return f


def _max_expr(terms):
    if not terms:
        return "0"
    e = terms[0]
    for t in terms[1:]:
        e = f"max({e},{t})"
    return e


def segment_filters(k, info, goal, t_slot, t_goal, style, layout, slow=False,
                    beat=None, beat_phase=0.0, cut_fx=True, cv=FULL, fx=None, extra=(), facecam=None):
    """Input k -> [mv{k}][ma{k}], exactly t_slot seconds, with the goal at t_goal.

    Plays at normal speed (or slow-mo after the goal when slow=True, with fx["speed_ramp"] a
    quick fast-forward into it), holds the last frame if the clip runs out, and adds the
    moment's punch, flash and shake (on the goal and every `extra` moment, in clip time),
    a punch on the cut, and small zoom pulses on the beat before the goal.
    Returns the filters and timing facts, including every moment's output time."""
    m = MONTAGE
    fo = fx or {}
    look_fx = style["fx"]
    f_slow = m["slowmo_factor"] if slow else 1.0
    lead = m["slow_lead"]
    ramp = bool(slow and fo.get("speed_ramp"))
    slow_out_start = max(0.0, t_goal - lead / f_slow)
    src_slow_start = goal - lead
    if ramp:
        fast_out = min(slow_out_start, RAMP["src"] / RAMP["speed"])
        src_fast_start = max(0.0, src_slow_start - fast_out * RAMP["speed"])
        fast_out = (src_slow_start - src_fast_start) / RAMP["speed"]
    else:
        src_fast_start, fast_out = src_slow_start, 0.0
    fast_out_start = slow_out_start - fast_out
    src_norm_start = max(0.0, src_fast_start - fast_out_start)
    src_slow_end = min(info["duration"], src_slow_start + (t_slot - slow_out_start) * f_slow)
    src_slow_start = max(src_norm_start, src_slow_start)
    src_fast_start = max(src_norm_start, min(src_fast_start, src_slow_start))
    norm_len = src_fast_start - src_norm_start
    fast_len = (src_slow_start - src_fast_start) / RAMP["speed"]

    def to_out(t):
        """Clip time -> output time in this segment (None when the moment isn't shown)."""
        if t < src_norm_start or t > src_slow_end:
            return None
        if t <= src_fast_start:
            return t - src_norm_start
        if t <= src_slow_start:
            return norm_len + (t - src_fast_start) / RAMP["speed"]
        return norm_len + fast_len + (t - src_slow_start) / f_slow

    actual_goal = to_out(goal) if to_out(goal) is not None else t_goal
    moments = [actual_goal] + [o for o in (to_out(t) for t in extra) if o is not None and o < t_slot - 0.05]

    FPS = cv.fps
    parts = [(src_norm_start, src_fast_start, 1.0), (src_fast_start, src_slow_start, RAMP["speed"]),
             (src_slow_start, src_slow_end, f_slow)]
    f = [f"[{k}:v]setsar=1,split=3[p0{k}][p1{k}][p2{k}]"]
    for i, (a, b, sp) in enumerate(parts):
        f.append(f"[p{i}{k}]trim={num(a)}:{num(max(a, b))},setpts=(PTS-STARTPTS)/{num(sp)},fps={FPS}[q{i}{k}]")
    f.append(f"[q0{k}][q1{k}][q2{k}]concat=n=3:v=1:a=0,tpad=stop_mode=clone:stop_duration={num(t_slot)},"
             f"trim=0:{num(t_slot)},setpts=PTS-STARTPTS[cv{k}]")

    on = fo.get("moment_fx", True) is not False
    Z = num(look_fx["zoom_amount"] if on else 0)
    R, D = num(look_fx["zoom_rise"]), num(look_fx["zoom_decay"])
    envs = [f"if(lt(it,{num(g)}-{R}),0,if(lt(it,{num(g)}),(it-({num(g)}-{R}))/{R},exp(-(it-{num(g)})/{D})))"
            for g in moments]
    zoom = f"1+{Z}*{_max_expr(envs)}"
    if fo.get("punch_in"):
        P = PUNCH
        pe = [f"if(lt(it,{num(g - P['rise'])}),0,if(lt(it,{num(g)}),(it-{num(g - P['rise'])})/{num(P['rise'])},"
              f"if(lt(it,{num(g + P['hold'])}),1,exp(-(it-{num(g + P['hold'])})/{num(P['decay'])}))))" for g in moments]
        zoom += f"+{num(P['amount'])}*{_max_expr(pe)}"
    if cut_fx:
        zoom += f"+{num(m['cut_punch'])}*exp(-it/0.12)"
    G = num(actual_goal)
    if beat:
        bt = num(beat)
        ph = num(beat_phase % beat)
        zoom += f"+{num(m['beat_pulse'])}*exp(-mod(it-{ph}+{bt}*1000,{bt})/0.07)*lt(it,{G}-0.3)"
    shake_amt = look_fx["shake_px"] * 2 * cv.s if on else 0
    if shake_amt:
        shake = "+".join(f"{num(shake_amt)}*sin(it*53)*exp(-(it-{num(g)})*{num(look_fx['shake_decay'])})"
                         f"*gte(it,{num(g)})*lt(it,{num(g)}+1.5)" for g in moments)
        shake_y = shake.replace("sin(it*53)", "cos(it*41)")
    else:
        shake = shake_y = "0"
    L = num(look_fx["flash_length"])
    flash = "+".join(f"{num(look_fx['flash'] if on else 0)}*max(0,1-(t-{num(g)})/{L})*gte(t,{num(g)})"
                     for g in moments)
    if cut_fx:
        flash += f"+{num(m['cut_flash'])}*max(0,1-t/0.06)"
    sat = "1+" + "+".join(f"{num(look_fx['saturation_kick'] if on else 0)}*max(0,1-(t-{num(g)})/({L}*4))"
                          f"*gte(t,{num(g)})" for g in moments)

    def effects(w, h):
        return (f"scale={w * 2}:{h * 2}:flags=bicubic,"
                f"zoompan=z='{zoom}':d=1:s={w}x{h}:fps={FPS}"
                f":x='iw/2-iw/zoom/2+{shake}':y='ih/2-ih/zoom/2+{shake_y}',"
                f"eq=brightness='{flash}':saturation='{sat}':eval=frame")

    f += compose_filters(f"cv{k}", f"mv{k}", info, layout, grade_filter(style["grade"]), cv, facecam, effects)

    if info["has_audio"]:
        f.append(f"[{k}:a]aresample={SR},aformat=channel_layouts=stereo,asplit=3[a0{k}][a1{k}][a2{k}]")
        f.append(f"[a0{k}]atrim={num(src_norm_start)}:{num(src_fast_start)},asetpts=PTS-STARTPTS[b0{k}]")
        if fast_len > 0.01:
            f.append(f"[a1{k}]atrim={num(src_fast_start)}:{num(src_slow_start)},asetpts=PTS-STARTPTS,"
                     f"atempo={num(RAMP['speed'])}[b1{k}]")
        else:
            f.append(f"[a1{k}]anullsink")
            f.append(f"anullsrc=r={SR}:cl=stereo,atrim=0:0.001[b1{k}]")
        if slow:      # slowed part: drop the clip audio, the music carries it
            f.append(f"[a2{k}]anullsink")
            f.append(f"[b0{k}][b1{k}]concat=n=2:v=0:a=1,apad,atrim=0:{num(t_slot)},asetpts=PTS-STARTPTS,"
                     f"afade=t=out:st={num(max(0, slow_out_start - 0.05))}:d=0.05[ma{k}]")
        else:
            f.append(f"[a2{k}]atrim={num(src_slow_start)}:{num(src_slow_end)},asetpts=PTS-STARTPTS[b2{k}]")
            f.append(f"[b0{k}][b1{k}][b2{k}]concat=n=3:v=0:a=1,apad,atrim=0:{num(t_slot)},"
                     f"asetpts=PTS-STARTPTS[ma{k}]")
    else:
        f.append(f"anullsrc=r={SR}:cl=stereo,atrim=0:{num(t_slot)}[ma{k}]")
    used_after = src_slow_end - src_slow_start
    needed_after = (t_slot - slow_out_start) * f_slow
    return f, {"actual_goal": actual_goal, "src_start": src_norm_start, "moments": moments,
               "normal_until": fast_out_start if slow else t_slot, "to_out": to_out,
               "held": max(0.0, needed_after - used_after) if not slow else 0.0}


def impact_sound():
    """A short bass hit with a whoosh on top, made once (no sound files are shipped)."""
    path = os.path.join(_work_root(), "impact-v1.wav")
    if os.path.exists(path):
        return path
    import wave
    n = int(0.9 * SR)
    t = np.arange(n) / SR
    rng = np.random.default_rng(7)
    boom = np.sin(2 * np.pi * np.cumsum(42 + 90 * np.exp(-t / 0.05)) / SR) * np.exp(-t / 0.32)
    hiss = rng.standard_normal(n) * np.exp(-t / 0.06)
    hiss = np.convolve(hiss, np.ones(6) / 6, mode="same") - np.convolve(hiss, np.ones(60) / 60, mode="same")
    x = 0.9 * boom + 0.35 * hiss
    x = np.tanh(1.6 * x) / np.tanh(1.6)
    x[: int(0.003 * SR)] *= np.linspace(0, 1, int(0.003 * SR))
    pcm = (np.clip(x, -1, 1) * 30000).astype("<i2")
    tmp = path + ".tmp"
    with wave.open(tmp, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    os.replace(tmp, path)
    return path


def bleep_spans(words, total, pad=0.04):
    """[(start, end)] output-time spans of the swear words (words carry "swear": True)."""
    spans = []
    for w in words:
        if w.get("swear") and w["t1"] > 0 and w["t0"] < total:
            a, b = max(0.0, w["t0"] - pad), min(total, w["t1"] + pad)
            if spans and a <= spans[-1][1]:
                spans[-1] = (spans[-1][0], max(spans[-1][1], b))
            else:
                spans.append((a, b))
    return spans[:80]


def audio_mix(clip_label, music_idx, total, opts, hits=(), hit_idx=None, bleeps=()):
    """[clip_label] + music input -> [aout]. hits: output times for the impact sound (input
    hit_idx); bleeps: [(start, end)] where the game + mic audio is replaced by a beep."""
    cv, mv = opts.get("clip_volume", 0.5), opts.get("music_volume", 1.0)
    f = []
    src = clip_label
    if bleeps:
        cond = "+".join(f"between(t,{num(a)},{num(b)})" for a, b in bleeps)
        f.append(f"[{src}]volume='if({cond},0,1)':eval=frame[clb]")
        f.append(f"sine=f=1000:r={SR},aformat=channel_layouts=stereo,atrim=0:{num(total)},"
                 f"volume='0.28*min(1,{cond})':eval=frame[beep]")
        f.append("[clb][beep]amix=inputs=2:duration=first:normalize=0[clbp]")
        src = "clbp"
    f.append(f"[{src}]volume={num(cv)}[cav]")
    layers = ["[cav]"]
    hits = [h for h in hits if 0 <= h < total - 0.05]
    if hits and hit_idx is not None:
        f.append(f"[{hit_idx}:a]aresample={SR},aformat=channel_layouts=stereo,asplit={len(hits)}"
                 + "".join(f"[h{i}]" for i in range(len(hits))))
        for i, h in enumerate(hits):
            ms = int(round(max(0.0, h - 0.02) * 1000))
            f.append(f"[h{i}]adelay={ms}|{ms},volume=0.8[hd{i}]")
            layers.append(f"[hd{i}]")
    if music_idx is not None:
        fo = min(1.5, total / 3)
        f.append(f"[{music_idx}:a]aresample={SR},aformat=channel_layouts=stereo,"
                 f"atrim=0:{num(total)},asetpts=PTS-STARTPTS,volume={num(mv)},"
                 f"afade=t=in:d=0.02,afade=t=out:st={num(total - fo)}:d={num(fo)}[mus]")
        layers.append("[mus]")
    if len(layers) == 1:
        f.append("[cav]anull[mix]")
    else:
        f.append("".join(layers) + f"amix=inputs={len(layers)}:duration=first:normalize=0[mix]")
    f.append(f"[mix]apad,atrim=0:{num(total)},loudnorm=I=-14:TP=-1.5:LRA=11,aresample={SR},"
             f"atrim=0:{num(total)}[aout]")
    return f


def expand_moments(clips, gap=1.5):
    """A clip with several moments becomes several clips (one montage slot each), split halfway
    between moments. Moments closer than `gap` stay together (the later ones as extras).
    Each result carries "_from": the index of the clip it came from."""
    out = []
    for i, c in enumerate(clips):
        _, _, a, b = effective(c)
        ms = sorted({round(float(t), 3) for t in [c["goal"]] + list(c.get("extra") or []) if a <= t <= b})
        groups = []
        for t in ms:
            if groups and t - groups[-1][-1] < gap:
                groups[-1].append(t)
            else:
                groups.append([t])
        if len(groups) <= 1:
            out.append(dict(c, extra=[t for t in ms if abs(t - c["goal"]) > 1e-3], _from=c.get("_from", i)))
            continue
        for j, g in enumerate(groups):
            lo = a if j == 0 else (groups[j - 1][-1] + g[0]) / 2
            hi = b if j == len(groups) - 1 else (g[-1] + groups[j + 1][0]) / 2
            main = c["goal"] if any(abs(t - c["goal"]) < 1e-3 for t in g) else g[0]
            out.append(dict(c, goal=main, extra=[t for t in g if abs(t - main) > 1e-3], trim_in=lo, trim_out=hi,
                            label=c.get("label") if main == c["goal"] else "", _from=c.get("_from", i)))
    return out


# ------------------------------------------------------------------ trimming
def effective(c):
    """A clip as the edit sees it after its start/end trim: (info, goal, trim_in, trim_out)."""
    info = c["info"]
    d = info["duration"]
    a = max(0.0, min(d, float(c.get("trim_in") or 0.0)))
    b = float(c.get("trim_out") or d)
    b = max(a + 0.2, min(d, b)) if b > 0 else d
    eff = dict(info, duration=round(b - a, 3))
    goal = max(0.0, min(eff["duration"], float(c["goal"]) - a))
    return eff, goal, a, b


def clip_input(c):
    _, _, a, b = effective(c)
    path = os.path.abspath(c["path"])
    if a <= 0.001 and b >= c["info"]["duration"] - 0.001:
        return ["-i", path]
    return ["-ss", num(a), "-t", num(b - a), "-i", path]


# ------------------------------------------------------------------ planning
def plan_montage(clips, song, opts):
    """clips: [{path, info, goal, slow, trim_in, trim_out}], song: beats.analyse() result.

    Each clip gets a slot of N beats; its goal lands on a beat (normally beat 5, moved
    when the clip has too little footage before/after), slot 1's goal on the drop.
    A clip with several moments gets a slot per moment (see expand_moments); each slot
    says which clip it came from ("clip")."""
    given = len(clips)
    clips = expand_moments(clips)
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
        fit = max(0, (len(beats) - 1 - outro - first) // N)
        what = "clips" if n == given else "moments"
        raise PlanError(f"The song is too short after the drop for {n} {what} at {N} beats each.",
                        _too_short_fixes(beats, song, first, n, N, outro, fit))
    slots = []
    for k, c in enumerate(clips):
        info, goal, _, _ = effective(c)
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
                      "goal_at": round(t_goal, 3), "goal_beat": k_gb + 1, "notes": notes,
                      "clip": c.get("_from", k)})
    music_start = beats[first]
    total = beats[first + N * n + outro] - music_start
    bt = (beats[-1] - beats[0]) / (len(beats) - 1)
    return {"slots": slots, "music_start": round(music_start, 3), "total": round(total, 3),
            "drop": round(beats[drop_i], 3), "beat": bt}


class PlanError(ValueError):
    """A plan that can't be made, with one-click ways out for the UI: [{label, set}]."""

    def __init__(self, msg, fixes=()):
        super().__init__(msg)
        self.fixes = list(fixes)


def _too_short_fixes(beats, song, first, n, N, outro, fit):
    fixes = []
    for nb in (4, 8):
        if nb < N and first + nb * n + outro < len(beats):
            fixes.append({"label": f"Cut every {nb} beats", "set": {"beats_per_clip": nb}})
    gb = min(MONTAGE["goal_beat"], N - 1)
    need = N * n + outro + gb            # beats from the drop's slot start to the end, plus the lead-in
    if len(beats) - 1 - need >= gb:
        latest = len(beats) - 1 - need + gb
        fixes.append({"label": f"Move the drop earlier (to {fmt_time(beats[latest])})",
                      "set": {"drop": round(beats[latest], 3)}})
    if 0 < fit < n:
        fixes.append({"label": f"Use only the first {fit} clip{'s' if fit > 1 else ''}", "set": {"keep_clips": fit}})
    return fixes


# ------------------------------------------------------------------ text, captions, watermark
FONT = "Arial Black"          # on every Mac and Windows PC; libass falls back elsewhere


def _ass_text(t):
    return str(t).replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def _ass_time(t):
    t = max(0.0, t)
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def safe_area(opts, cv=FULL):
    z = SAFE.get(opts.get("platform") or "all", SAFE["all"])
    return {k: z[k] * cv.s for k in ("top", "bottom", "left", "right")}


POP = r"{\fscx55\fscy55\t(0,110,\fscx112\fscy112)\t(110,200,\fscx100\fscy100)\fad(60,160)}"


def caption_phrases(words, max_words=3, gap=0.6):
    """Group timed words [{t0, t1, text}] into short on-screen phrases."""
    phrases, cur = [], []
    for w in words:
        if cur and (len(cur) >= max_words or w["t0"] - cur[-1]["t1"] > gap
                    or cur[-1]["text"].rstrip()[-1:] in ".?!,"):
            phrases.append(cur)
            cur = []
        cur.append(w)
    if cur:
        phrases.append(cur)
    return phrases


def ass_script(opts, cv, total, goals=(), words=()):
    """Subtitles file with the title card, goal text, captions and watermark text.

    goals: [(output time, text)]; words: [{t0, t1, text}] in output time."""
    z = safe_area(opts, cv)
    s = cv.s
    cx = (z["left"] + cv.w - z["right"]) / 2
    out = ["[Script Info]", "ScriptType: v4.00+", f"PlayResX: {cv.w}", f"PlayResY: {cv.h}",
           "WrapStyle: 0", "ScaledBorderAndShadow: yes", "", "[V4+ Styles]",
           "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
           "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
           "Alignment, MarginL, MarginR, MarginV, Encoding",
           f"Style: Title,{FONT},{int(92 * s)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,"
           f"{num(7 * s)},{num(3 * s)},5,0,0,0,1",
           f"Style: Goal,{FONT},{int(124 * s)},&H0033D6FF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,"
           f"{num(8 * s)},{num(4 * s)},5,0,0,0,1",
           f"Style: Cap,{FONT},{int(74 * s)},&H00FFFFFF,&H00FFFFFF,&H00000000,&H78000000,-1,0,0,0,100,100,0,0,1,"
           f"{num(6 * s)},{num(2 * s)},5,0,0,0,1",
           f"Style: Mark,Arial,{int(38 * s)},&H30FFFFFF,&H00FFFFFF,&H90000000,&H00000000,-1,0,0,0,100,100,0,0,1,"
           f"{num(2 * s)},0,7,0,0,0,1",
           "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]

    def ev(a, b, style, text, layer=0):
        out.append(f"Dialogue: {layer},{_ass_time(a)},{_ass_time(b)},{style},,0,0,0,,{text}")

    title = _ass_text(opts.get("title") or "").upper()
    if title:
        top_marks = (opts.get("watermark_text") or opts.get("watermark_image")) and \
            (opts.get("watermark_pos") or "top-left") != "bottom-left"
        y = z["top"] + (250 if top_marks else 110) * s
        size, text = fit_text(title, cv.w - z["left"] - z["right"] - 40 * s, 92 * s)
        ev(0.05, min(total, 2.2), "Title", rf"{{\pos({num(cx)},{num(y)})\q2\fs{int(size)}}}" + POP + text, 2)
    for t, text in goals:
        text = _ass_text(text)
        if text and t < total:
            size, text = fit_text(text.upper(), cv.w - z["left"] - z["right"] - 40 * s, 124 * s)
            ev(t, min(total, t + 1.4), "Goal",
               rf"{{\pos({num(cx)},{num(cv.h * 0.36)})\q2\fs{int(size)}}}" + POP + text, 3)
    cap_y = min(cv.h - z["bottom"] - 90 * s, cv.h * 0.70)
    hi = r"{\c&H0033D6FF&\fscx108\fscy108}"
    phrases = caption_phrases(list(words))
    for k, ph in enumerate(phrases):
        texts = [_ass_text(w["text"]).upper() for w in ph]
        nxt = phrases[k + 1][0]["t0"] if k + 1 < len(phrases) else total   # never two phrases at once
        for i, w in enumerate(ph):
            a = w["t0"]
            b = ph[i + 1]["t0"] if i + 1 < len(ph) else min(w["t1"] + 0.25, total, nxt)
            if b <= a or a >= total:
                continue
            parts = [(hi + t + r"{\r}") if j == i else t for j, t in enumerate(texts)]
            ev(a, b, "Cap", rf"{{\pos({num(cx)},{num(cap_y)})\q2}}" + " ".join(parts), 1)
    mark = _ass_text(opts.get("watermark_text") or "")
    if mark:
        x, y, an = _corner(opts.get("watermark_pos"), z, cv, 0, 0)
        ev(0, total, "Mark", rf"{{\an{an}\pos({num(x)},{num(y)})}}" + mark, 4)
    return "\n".join(out) + "\n"


def _corner(pos, z, cv, w, h):
    """Top-left x, y for a w x h box (or a text anchor when w = h = 0) in a safe corner."""
    pad = 24 * cv.s
    left, right = z["left"] + pad, cv.w - z["right"] - pad
    top, bottom = z["top"] + pad, cv.h - z["bottom"] - pad
    if pos == "top-right":
        return (right - w, top, 9)
    if pos == "bottom-left":
        return (left, bottom - h, 1)
    return (left, top, 7)


def fit_text(text, width, size, wide=0.72):
    """Font size, and line breaks (up to 3 lines), so bold text fits in `width` pixels as big as it can."""
    words = text.split()
    best = (min(size, width / max(1, len(text) * wide)), text)
    for lines in (2, 3):
        if len(words) < lines:
            break
        # greedy split into `lines` lines of similar length
        target = len(text) / lines
        rows, cur = [], []
        for w in words:
            if cur and len(" ".join(cur + [w])) > target * 1.15 and len(rows) < lines - 1:
                rows.append(" ".join(cur))
                cur = []
            cur.append(w)
        rows.append(" ".join(cur))
        sz = min(size, width / max(1, max(len(r) for r in rows) * wide))
        if sz > best[0] * 1.25:
            best = (sz, r"\N".join(rows))
    return max(best[0], size * 0.3), best[1]


def needs_text(opts, goals=(), words=()):
    return bool(opts.get("title") or opts.get("watermark_text") or any(t for _, t in goals) or words)


def finish_video(f, label, inputs, opts, cv, total, goals=(), words=()):
    """Add text (as an .ass file written by _render) and the logo watermark to [label] -> [vout]."""
    ass = None
    if needs_text(opts, goals, words) and system.has_filter("ass"):   # no libass: video without text
        ass = ass_script(opts, cv, total, goals, words)
        f.append(f"[{label}]ass=filename=overlay.ass[txt]")
        label = "txt"
    img = opts.get("watermark_image")
    if img and os.path.isfile(img):
        idx = sum(1 for a in inputs if a == "-i")
        inputs += ["-i", os.path.abspath(img)]
        size = int(170 * cv.s)
        z = safe_area(opts, cv)
        pos = opts.get("watermark_pos") or "top-left"
        if opts.get("watermark_text") and pos == "top-left":
            pos = "top-right"                   # keep logo and channel name apart
        x, y, _ = _corner(pos, z, cv, size, size)
        f.append(f"[{idx}:v]format=rgba,scale={size}:{size}:force_original_aspect_ratio=decrease,"
                 f"colorchannelmixer=aa=0.85[wm]")
        f.append(f"[{label}][wm]overlay=x={int(x)}:y={int(y)}:format=auto[wmo]")
        label = "wmo"
    f.append(f"[{label}]format=yuv420p,setsar=1[vout]")
    return ass


def clip_words(c, a=None):
    """Caption words for a clip in trimmed-clip time."""
    if a is None:
        _, _, a, _ = effective(c)
    return [{"t0": w["t0"] - a, "t1": w["t1"] - a, "text": w["text"], "swear": bool(w.get("swear"))}
            for w in (c.get("words") or [])]


# ------------------------------------------------------------------ rendering
def _run_ffmpeg(cmd, total, progress, should_cancel, workdir):
    """Run ffmpeg, reporting progress 0..1. Raises Cancelled / RenderError."""
    err_path = os.path.join(workdir, "ffmpeg-errors.txt")
    with open(err_path, "w", encoding="utf-8") as err:
        proc = subprocess.Popen(cmd[:1] + ["-progress", "pipe:1", "-nostats"] + cmd[1:],
                                stdout=subprocess.PIPE, stderr=err, stdin=subprocess.DEVNULL, cwd=workdir,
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
        raise RenderError(friendly_error(tail, proc.returncode), tail)
    progress(1.0)


def friendly_error(text, code=None):
    """Turn ffmpeg's last words into something a person can act on."""
    low = text.lower()
    rules = [
        (("no space left", "disk full", "not enough space"),
         "Your disk is full. Free up some space (or save to another drive) and try again."),
        (("permission denied", "operation not permitted", "access is denied"),
         "Kirinuki isn't allowed to save in that folder. Choose another folder under Save to."),
        (("invalid data found", "moov atom not found", "end of file", "corrupt"),
         "One of the clips looks damaged or incomplete. Remove it, or re-download it, and try again."),
        (("no such file", "does not exist"),
         "A clip or the song was moved or deleted. Add it again."),
        (("cannot allocate memory", "out of memory"),
         "Your computer ran out of memory. Close other apps, or use Quick draft, and try again."),
        (("error while opening encoder", "could not open encoder", "nvenc", "videotoolbox", "_qsv", "_amf"),
         "The graphics chip couldn't encode this video. Turn off “Use graphics chip” and try again."),
    ]
    for keys, msg in rules:
        if any(k in low for k in keys):
            return msg
    return f"ffmpeg failed (exit {code}): {text}" if code is not None else text


# ---- encoders
_hw = {"checked": False, "name": None}
_hw_lock = threading.Lock()
HW_CANDIDATES = ["h264_videotoolbox"] if system.IS_MAC else ["h264_nvenc", "h264_qsv", "h264_amf"] \
    if system.IS_WIN else ["h264_nvenc", "h264_vaapi"]


def hardware_encoder():
    """The first graphics-chip H.264 encoder that really works here, or None (checked once)."""
    with _hw_lock:
        if _hw["checked"]:
            return _hw["name"]
        _hw["checked"] = True
        try:
            have = system.run([system.tool("ffmpeg"), "-hide_banner", "-encoders"]).stdout
        except Exception:  # noqa: BLE001
            return None
        for enc in HW_CANDIDATES:
            if enc == "h264_vaapi" or f" {enc} " not in have:
                continue
            p = system.run([system.tool("ffmpeg"), "-v", "error", "-f", "lavfi", "-i",
                            f"color=c=gray:s={W}x{H}:r={FPS}:d=0.3", "-pix_fmt", "yuv420p",
                            "-c:v", enc, "-f", "null", "-"], timeout=30)
            if p.returncode == 0:
                _hw["name"] = enc
                break
        return _hw["name"]


def video_codec_args(opts, encoder=None):
    quality = "preview" if opts.get("preview") else opts.get("quality", "high")
    enc = encoder or "libx264"
    if enc == "h264_videotoolbox":
        rate = {"preview": "3M", "draft": "8M"}.get(quality, "16M")
        return ["-c:v", enc, "-b:v", rate, "-maxrate", rate, "-bufsize", rate, "-profile:v", "high", "-allow_sw", "1"]
    if enc == "h264_nvenc":
        cq = {"preview": "30", "draft": "25"}.get(quality, "19")
        return ["-c:v", enc, "-preset", "p5", "-rc", "vbr", "-cq", cq, "-b:v", "0", "-profile:v", "high"]
    if enc == "h264_qsv":
        q = {"preview": "30", "draft": "25"}.get(quality, "20")
        return ["-c:v", enc, "-global_quality", q, "-profile:v", "high"]
    if enc == "h264_amf":
        q = {"preview": "30", "draft": "25"}.get(quality, "20")
        return ["-c:v", enc, "-quality", "quality", "-rc", "cqp", "-qp_i", q, "-qp_p", q, "-profile:v", "high"]
    preset, crf = {"preview": ("ultrafast", 30), "draft": ("veryfast", 24)}.get(quality, ("medium", 18))
    return ["-c:v", "libx264", "-preset", preset, "-crf", str(crf), "-profile:v", "high"]


def _encode_args(total, out, opts, encoder=None):
    cv = canvas(opts)
    return (["-t", num(total)] + video_codec_args(opts, encoder) +
            ["-pix_fmt", "yuv420p", "-r", str(cv.fps), "-c:a", "aac",
             "-b:a", "128k" if opts.get("preview") else "192k", "-movflags", "+faststart", out])


def render_montage(clips, song_path, song, opts, out, progress, should_cancel):
    """The montage. Each clip's segment (the heavy part: zoom, shake, grade) is rendered in its
    own ffmpeg process, several at once, then one quick pass joins them with the music, text
    and watermark. One big filter graph would keep a single core busy and the rest idle."""
    clips = expand_moments(clips)
    plan = plan_montage(clips, song, opts)
    style = look_of(opts)
    layout = opts.get("layout", "zoom")
    cv = canvas(opts)
    goals, words, segs, hits, said = [], [], [], [], []
    for k, (c, slot) in enumerate(zip(clips, plan["slots"])):
        info, goal, a, _ = effective(c)
        sf, meta = segment_filters(0, info, goal, slot["length"], slot["goal_at"], style, layout,
                                   slow=bool(c.get("slow")), beat=plan["beat"], beat_phase=0.0,
                                   cut_fx=True, cv=cv, fx=opts, extra=[t - a for t in c.get("extra") or []],
                                   facecam=facecam_setup(opts))
        segs.append((clip_input(c), sf, slot["length"]))
        goals.append((slot["start"] + meta["actual_goal"], c.get("label")))
        hits += [slot["start"] + t for t in meta["moments"]]
        src0, keep = meta["src_start"], meta["normal_until"]
        for w in clip_words(c, a):
            t0 = w["t0"] - src0
            if 0 <= t0 and w["t1"] - src0 <= keep + 0.05:
                said.append(dict(w, t0=slot["start"] + t0, t1=slot["start"] + w["t1"] - src0))
    if opts.get("captions"):
        words = said
    n = len(clips)
    seg_dir = tempfile.mkdtemp(prefix="segments-", dir=_work_root())
    try:
        files = _render_segments(segs, seg_dir, cv, lambda x: progress(0.85 * x), should_cancel)
        inputs, f = [], []
        for p in files:
            inputs += ["-i", p]
        f.append("".join(f"[{k}:v][{k}:a]" for k in range(n)) + f"concat=n={n}:v=1:a=1[vcat][clipa]")
        inputs += ["-ss", num(plan["music_start"]), "-i", os.path.abspath(song_path)]
        hit_idx = None
        if opts.get("impact_sound") and hits:
            inputs += ["-i", impact_sound()]
            hit_idx = n + 1
        bleeps = bleep_spans(said, plan["total"]) if opts.get("bleep") else []
        f += audio_mix("clipa", n, plan["total"], opts, hits if hit_idx else (), hit_idx, bleeps)
        ass = finish_video(f, "vcat", inputs, opts, cv, plan["total"], goals, words)
        result = _render(inputs, f, plan["total"], out, opts, lambda x: progress(0.85 + 0.15 * x),
                         should_cancel, ass)
    finally:
        shutil.rmtree(seg_dir, ignore_errors=True)
    return result, plan


def _render_segments(segs, folder, cv, progress, should_cancel):
    """Render [(inputs, filters, length)] to near-lossless files in parallel; returns their paths."""
    done = [0.0] * len(segs)
    total = sum(length for _, _, length in segs) or 1.0
    files = [os.path.join(folder, f"seg{k:03d}.mkv") for k in range(len(segs))]
    workers = max(1, min(len(segs), (os.cpu_count() or 4) // 2, 6))
    failed = threading.Event()

    def one(k):
        inputs, sf, length = segs[k]

        def prog(x):
            done[k] = x * length
            progress(sum(done) / total)

        cmd = ([system.tool("ffmpeg"), "-y", "-hide_banner", "-v", "error"] + inputs +
               ["-filter_complex", ";".join(sf), "-map", "[mv0]", "-map", "[ma0]", "-t", num(length),
                "-c:v", "libx264", "-preset", "ultrafast", "-crf", "10" if cv is FULL else "16",
                "-pix_fmt", "yuv420p", "-r", str(cv.fps), "-c:a", "pcm_s16le", files[k]])
        work = tempfile.mkdtemp(prefix=f"seg{k}-", dir=folder)
        _run_ffmpeg(cmd, length, prog, lambda: should_cancel() or failed.is_set(), work)

    with ThreadPoolExecutor(workers) as pool:
        futures = [pool.submit(one, k) for k in range(len(segs))]
        first_error = None
        for fu in futures:
            try:
                fu.result()
            except Exception as e:  # noqa: BLE001
                failed.set()
                if first_error is None or isinstance(first_error, Cancelled):
                    first_error = e
        if first_error is not None:
            raise first_error
    return files


def render_single(clip, song_path, song, opts, out, progress, should_cancel):
    """One clip as its own Short: full clip, effects on every moment, the song's drop on the goal."""
    style = look_of(opts)
    cv = canvas(opts)
    info, goal, a, _ = effective(clip)
    total = info["duration"]
    inputs = clip_input(clip)
    music_idx, beat, phase = None, None, 0.0
    if song_path and song:
        drop = float(opts["drop"]) if opts.get("drop") is not None else song["drop"]
        music_start = max(0.0, drop - goal)
        beats_ = song["beats"]
        beat = (beats_[-1] - beats_[0]) / (len(beats_) - 1)
        phase = (drop - music_start)            # output time of the drop beat
        inputs += ["-ss", num(music_start), "-i", os.path.abspath(song_path)]
        music_idx = 1
    sf, meta = segment_filters(0, info, goal, total, goal, style, opts.get("layout", "zoom"),
                               beat=beat, beat_phase=phase, cut_fx=False, cv=cv, fx=opts,
                               extra=[t - a for t in clip.get("extra") or []], facecam=facecam_setup(opts))
    hit_idx = None
    if opts.get("impact_sound"):
        inputs += ["-i", impact_sound()]
        hit_idx = 2 if music_idx is not None else 1
    said = [w for w in clip_words(clip) if w["t0"] >= 0]
    bleeps = bleep_spans(said, total) if opts.get("bleep") else []
    f = sf + audio_mix("ma0", music_idx, total, opts, meta["moments"] if hit_idx else (), hit_idx, bleeps)
    words = said if opts.get("captions") else []
    ass = finish_video(f, "mv0", inputs, opts, cv, total, [(meta["actual_goal"], clip.get("label"))], words)
    return _render(inputs, f, total, out, opts, progress, should_cancel, ass)


ENHANCE = {"denoise": "hqdn3d=1.5:1.5:4:4"}     # light cleanup of stream/Twitch compression


def render_enhanced(clip, opts, out, progress, should_cancel):
    """The whole clip, just made to look and sound better: compression noise cleaned up,
    the look's colour grade and sharpening, 1080x1920 at 60 fps, audio levelled to -14 LUFS.
    No cuts, zooms, flashes or music (text, captions and the watermark still apply)."""
    style = look_of(opts)
    cv = canvas(opts)
    info, goal, _, _ = effective(clip)
    total = info["duration"]
    inputs = clip_input(clip)
    f = [f"[0:v]{ENHANCE['denoise']},fps={cv.fps},setsar=1[src]"]
    f += compose_filters("src", "enh", info, opts.get("layout", "zoom"), grade_filter(style["grade"]), cv,
                         facecam_setup(opts))
    said = [w for w in clip_words(clip) if w["t0"] >= 0]
    bleeps = bleep_spans(said, total) if opts.get("bleep") else []
    if info["has_audio"]:
        f.append(f"[0:a]aresample={SR},aformat=channel_layouts=stereo,atrim=0:{num(total)},asetpts=PTS-STARTPTS[ea]")
        f += audio_mix("ea", None, total, dict(opts, clip_volume=1.0), bleeps=bleeps)
    else:
        f.append(f"anullsrc=r={SR}:cl=stereo,atrim=0:{num(total)}[aout]")
    words = said if opts.get("captions") else []
    ass = finish_video(f, "enh", inputs, opts, cv, total, [(goal, clip.get("label"))], words)
    return _render(inputs, f, total, out, opts, progress, should_cancel, ass)


def _render(inputs, graph, total, out, opts, progress, should_cancel, ass=None):
    """Encode, on the graphics chip when allowed and it works, otherwise (or on failure) on the CPU."""
    hw = hardware_encoder() if opts.get("gpu", True) else None
    try:
        return _render_with(inputs, graph, total, out, opts, progress, should_cancel, ass, hw)
    except RenderError:
        if not hw:
            raise
        return _render_with(inputs, graph, total, out, opts, progress, should_cancel, ass, None)


def _render_with(inputs, graph, total, out, opts, progress, should_cancel, ass, encoder):
    work = tempfile.mkdtemp(prefix="render-", dir=_work_root())
    out = os.path.abspath(out)
    tmp_out = out + ".partial.mp4"
    try:
        if ass:
            with open(os.path.join(work, "overlay.ass"), "w", encoding="utf-8") as fh:
                fh.write(ass)
        cmd = ([system.tool("ffmpeg"), "-y", "-hide_banner", "-v", "error"] + inputs +
               ["-filter_complex", ";".join(graph), "-map", "[vout]", "-map", "[aout]"] +
               _encode_args(total, tmp_out, opts, encoder))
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
