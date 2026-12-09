"""Local web app server.

Listens on 127.0.0.1 only. Every API call must carry the random per-launch token and a
matching Host header, so other websites can't drive it. Media (clip previews, thumbnails,
the song, finished videos) is served only for files the user picked or the app made.
The server opens the app window on start and quits after 15 idle minutes (never mid-render).

Renders go through a queue: one job runs at a time, the rest wait their turn. Every
finished video is added to the render history, together with the edit that made it, so it
can be opened again and re-rendered with changes.
"""
import hashlib
import json
import logging
import logging.handlers
import mimetypes
import os
import re
import secrets
import shutil
import socket
import socketserver
import threading
import time
import traceback
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import APP_NAME, __version__, beats, captions, demo, engine, games, system, updater, youtube

IDLE_LIMIT = 15 * 60
TOKEN = secrets.token_urlsafe(18)
THEMES = ("light", "dark", "blue")
HISTORY_MAX = 200
UPLOAD_MAX = 16 * 1024 ** 3
log = logging.getLogger("kirinuki")

state = {"last_seen": time.time(), "queue": [], "clips": {}, "songs": {}, "media": {}, "preview": None,
         "base": None, "server": None, "watch": {"folder": None, "seen": {}, "new": [], "error": None},
         "highlights": {}}
lock = threading.Lock()
wake = threading.Event()

PREFS = {"text_size": (1.0, 1.15, 1.3), "sound": (True, False), "notify": (True, False), "gpu": (True, False),
         "auto_update": (True, False), "own_window": (True, False), "reduce_motion": (False, True),
         "safe_guides": (True, False), "tour_done": (False, True), "watch_on": (False, True)}


def _setup_logging():
    handler = logging.handlers.RotatingFileHandler(
        os.path.join(system.data_dir(), "log.txt"), maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


# ------------------------------------------------------------------ media registry
def _id(path):
    return hashlib.sha1(os.path.abspath(path).encode("utf-8")).hexdigest()[:16]


def register_media(path):
    mid = _id(path)
    state["media"][mid] = os.path.abspath(path)
    return mid


def _cache_dir(name):
    p = os.path.join(system.data_dir(), "cache", name)
    os.makedirs(p, exist_ok=True)
    return p


# ------------------------------------------------------------------ clips and songs
def describe_clip(info):
    """A friendly one-liner about the clip's format, e.g. '4K · 30 fps · 16:9, will be zoomed'."""
    w, h = info["width"], info["height"]
    long_side = max(w, h)
    res = "4K" if long_side >= 3800 else "1440p" if long_side >= 2500 else "1080p" if long_side >= 1900 \
        else "720p" if long_side >= 1270 else f"{min(w, h)}p"
    fps = info.get("fps")
    bits = [res] + ([f"{round(fps)} fps"] if fps else []) + ["9:16" if info["vertical"] else "16:9"]
    tips = []
    if long_side < 1270:
        tips.append("low resolution, it may look soft")
    if fps and fps < 50:
        tips.append("under 60 fps, motion is smoothed to 60")
    return " · ".join(bits), tips


def detect(path, info, d=None):
    """Find a clip's moments with the game pack and detection options in d:
    {"game", "feed" (region or None), "voice" (bool)}."""
    d = d or {}
    words = None
    if d.get("voice") and captions.model_ready():
        try:
            words = captions.words(path)
        except Exception:  # noqa: BLE001
            words = None
    return games.find_moments(path, info["duration"], d.get("game") or games.DEFAULT, d.get("feed"), words)


def add_clip(path, d=None, part=None):
    """Load a clip (cached), finding its moments. part=[start, end, goal, extra]: one highlight
    of a long recording, which becomes its own clip, trimmed to that window."""
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise ValueError("That file isn't there any more (moved or deleted?).")
    st = os.stat(path)
    key = f"{path}|{st.st_size}|{int(st.st_mtime)}"
    if part:
        key += f"|{float(part[0]):.2f}"
    cid = _id(key)
    with lock:
        if cid in state["clips"]:
            return state["clips"][cid]
    info = engine.probe(path)
    extra = []
    saved = load_settings().get("goals", {}).get(path) if not part else None
    if part:
        goal, conf, how = float(part[2]), 1.0, "auto"
        extra = [float(t) for t in (part[3] if len(part) > 3 else [])]
    elif info["duration"] > games.LONG_CLIP:
        goal, conf, how = round(min(5.0, info["duration"] / 2), 2), 0.0, "long"
    elif saved is not None:
        goal, conf, how = float(saved), 1.0, "saved"
    else:
        m = detect(path, info, d)
        goal, conf, how, extra = float(m["main"]), float(m["confidence"]), "auto", m["extra"]
    thumb = os.path.join(_cache_dir("thumbs"), cid + ".jpg")
    if not os.path.exists(thumb):
        engine.thumbnail(path, min(goal, info["duration"] - 0.1), thumb)
    playable = path
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".mp4", ".m4v", ".mov") or info.get("vcodec") not in ("h264",):
        prev = os.path.join(_cache_dir("previews"), cid + ".mp4")
        if os.path.exists(prev) or engine.browser_preview(path, prev):
            playable = prev
    summary, tips = describe_clip(info)
    name = os.path.basename(path)
    if part:
        name += f" · {engine.fmt_time(float(part[2]))}"
    clip = {"id": cid, "path": path, "name": name, "info": info,
            "goal": round(goal, 2), "extra": [round(t, 2) for t in extra], "confidence": round(conf, 2),
            "goal_source": how, "summary": summary, "tips": tips, "long": not part and info["duration"] > games.LONG_CLIP,
            "part": [round(float(part[0]), 2), round(float(part[1]), 2)] if part else None,
            "thumb": register_media(thumb) if os.path.exists(thumb) else None,
            "video": register_media(playable)}
    with lock:
        state["clips"][cid] = clip
    return clip


def redetect(body):
    """Find the moments again (another game picked, kill feed or voice turned on)."""
    d = _detect_opts(body)
    out = {}
    for cid in (body.get("ids") or [])[:200]:
        c = state["clips"].get(cid)
        if not c or c.get("long") or c.get("part"):
            continue
        m = detect(c["path"], c["info"], d)
        c.update(goal=round(float(m["main"]), 2), extra=[round(t, 2) for t in m["extra"]],
                 confidence=float(m["confidence"]), goal_source="auto")
        out[cid] = {"goal": c["goal"], "extra": c["extra"], "confidence": c["confidence"], "how": m["how"]}
    return {"clips": out}


def _detect_opts(body):
    o = body.get("detect") or {}
    gid = o.get("game") if o.get("game") in games.GAMES else games.DEFAULT
    feed = None
    if o.get("feed"):
        feed = _box(o.get("feed_region")) or games.GAMES[gid]["feed"]
    return {"game": gid, "feed": feed, "voice": bool(o.get("voice"))}


def _frac(v, default):
    try:
        return max(0.0, min(1.0, float(v)))
    except (TypeError, ValueError):
        return default


def _box(v):
    """A [x, y, w, h] box in fractions of the frame, or None."""
    try:
        x, y, w, h = [float(t) for t in v]
    except (TypeError, ValueError):
        return None
    if not (0 <= x < 1 and 0 <= y < 1 and 0.03 <= w <= 1 and 0.03 <= h <= 1):
        return None
    return [round(x, 4), round(y, 4), round(min(w, 1 - x), 4), round(min(h, 1 - y), 4)]


def find_highlights(body):
    """Start looking for the best moments in a long recording; poll with the same id."""
    cid = body.get("id")
    c = state["clips"].get(cid)
    if not c:
        raise ValueError("That recording isn't loaded any more. Add it again.")
    job = state["highlights"].get(cid)
    if body.get("poll"):
        if not job:
            return {"state": "none"}
        return {k: v for k, v in job.items() if k != "thread"}
    if job and job["state"] == "working":
        return {k: v for k, v in job.items() if k != "thread"}
    d = _detect_opts(body)
    count = max(2, min(20, int(body.get("count") or 8)))
    job = {"state": "working", "detail": "Starting…", "clips": [], "error": None}
    state["highlights"][cid] = job

    def run():
        try:
            wins = games.highlights(c["path"], c["info"]["duration"], d["game"], d["feed"], count,
                                    lambda msg: job.update(detail=msg))
            if not wins:
                raise ValueError("No big moments stood out. Try another game in the list, or trim it by hand.")
            job["detail"] = f"Found {len(wins)} moments. Making the clips…"
            job["clips"] = [add_clip(c["path"], d, [w["start"], w["end"], w["goal"], w["extra"]]) for w in wins]
            job["state"] = "done"
        except Exception as e:  # noqa: BLE001
            job.update(state="failed", error=str(e)[:300])
            log.error("highlights failed: %s", e)

    threading.Thread(target=run, daemon=True).start()
    return {k: v for k, v in job.items() if k != "thread"}


# ------------------------------------------------------------------ watch folder
def watch_status():
    w = state["watch"]
    with lock:
        new, w["new"] = w["new"], []
    return {"folder": w["folder"], "new": new, "error": w["error"]}


def _watch_tick():
    """Look for new videos in the watched folder. A file counts once its size has stopped
    changing (the recorder has finished writing it). Files there before watching began are skipped."""
    p = prefs()
    folder = load_settings().get("watch_folder")
    w = state["watch"]
    if not p.get("watch_on") or not folder:
        w.update(folder=None, seen={}, error=None)
        return
    if not os.path.isdir(folder):
        w["error"] = "The watched folder isn't there any more."
        return
    if w["folder"] != folder:                 # start: everything already there counts as seen
        w.update(folder=folder, seen={}, error=None)
        for name in os.listdir(folder):
            w["seen"][os.path.join(folder, name)] = -1
        return
    w["error"] = None
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if os.path.splitext(name)[1].lower() not in system.VIDEO_EXTS or not os.path.isfile(path):
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        before = w["seen"].get(path)
        if before == -1 or (isinstance(before, str)):
            continue
        if before is not None and before == size and size > 0:
            w["seen"][path] = "done"
            with lock:
                w["new"].append(path)
        else:
            w["seen"][path] = size


def _watcher():
    while True:
        try:
            _watch_tick()
        except Exception as e:  # noqa: BLE001
            state["watch"]["error"] = str(e)[:200]
        time.sleep(2.0)


def friendly_clip_error(path, e):
    name = os.path.basename(path)
    msg = str(e)
    if "Not a video" in msg or "No video" in msg:
        ext = os.path.splitext(name)[1].lower()
        if ext in system.AUDIO_EXTS:
            return f"{name} is a song, not a clip. Drop it on the Song card instead."
        return f"{name} isn't a video Kirinuki can read. Is it still downloading, or a different kind of file?"
    return f"{name}: {msg}"


SAFE_HINTS = ("ncs", "nocopyrightsounds", "no copyright", "royalty free", "royalty-free", "creative commons",
              "cc-by", "cc by", "copyright free", "epidemic sound", "artlist", "streambeats", "pixabay")


def song_rights(path, tags):
    """Best guess at whether YouTube may claim this song. Never a promise either way."""
    if os.path.dirname(os.path.abspath(path)) == os.path.join(system.data_dir(), "demo"):
        return {"level": "ok", "text": "Kirinuki's own sample song: free to use."}
    text = " ".join([os.path.basename(path)] + [str(v) for v in tags.values()]).lower()
    if any(h in text for h in SAFE_HINTS):
        return {"level": "ok", "text": "Looks like royalty-free music. Check its licence and credit the artist "
                                       "if it asks you to."}
    isrc = tags.get("tsrc") or tags.get("isrc")
    label = tags.get("publisher") or tags.get("label") or tags.get("copyright")
    artist = tags.get("artist") or tags.get("album_artist")
    who = f" by {artist}" if artist else ""
    if isrc or label or (artist and tags.get("album")):
        return {"level": "warn", "text": f"This looks like a released song{who}. YouTube may put a copyright "
                                         "claim on your Short (the ads money goes to the label) or mute it. "
                                         "Royalty-free music avoids that."}
    return {"level": "unknown", "text": "Can't tell whether this song is copyrighted. If it's from a label, "
                                        "YouTube may claim or mute your Short."}


def _tags(path):
    try:
        p = system.run([system.tool("ffprobe"), "-v", "error", "-show_entries", "format_tags", "-of", "json", path])
        tags = (json.loads(p.stdout or "{}").get("format") or {}).get("tags") or {}
        return {str(k).lower(): v for k, v in tags.items()}
    except Exception:  # noqa: BLE001
        return {}


def add_song(path):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise ValueError("That song isn't there any more (moved or deleted?).")
    if os.path.splitext(path)[1].lower() in system.VIDEO_EXTS and not path.lower().endswith(".m4a"):
        pass                                             # a video's soundtrack works as a song too
    st = os.stat(path)
    sid = _id(f"{path}|{st.st_size}|{int(st.st_mtime)}")
    with lock:
        if sid in state["songs"]:
            return state["songs"][sid]
    cache = os.path.join(_cache_dir("songs"), sid + ".json")
    an = None
    if os.path.exists(cache):
        try:
            with open(cache, encoding="utf-8") as fh:
                an = json.load(fh)
        except (OSError, ValueError):
            an = None
    if an is None:
        an = beats.analyse(path)
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump(an, fh)
    song = {"id": sid, "path": path, "name": os.path.splitext(os.path.basename(path))[0],
            "audio": register_media(path), "rights": song_rights(path, _tags(path)), **an}
    with lock:
        state["songs"][sid] = song
    return song


def _clip_list(items):
    """UI clip entries [{id, goal, slow, trim_in, trim_out, label}] -> engine clip dicts."""
    out = []
    for it in items:
        c = state["clips"].get(it.get("id"))
        if not c:
            raise ValueError("A clip is no longer loaded. Remove it and add it again.")
        d = c["info"]["duration"]
        goal = float(it.get("goal", c["goal"]))
        if not 0 <= goal <= d:
            raise ValueError(f"The goal time for {c['name']} is outside the clip.")
        t_in = max(0.0, min(d, float(it.get("trim_in") or 0)))
        t_out = float(it.get("trim_out") or d)
        t_out = d if t_out <= 0 else max(t_in + 0.2, min(d, t_out))
        if not t_in <= goal <= t_out:
            raise ValueError(f"The big moment in {c['name']} is outside its trimmed part. Move it or the trim.")
        extra = []
        for t in (it.get("extra") or [])[:20]:
            t = float(t)
            if t_in <= t <= t_out and abs(t - goal) > 0.05:
                extra.append(t)
        out.append({"id": c["id"], "path": c["path"], "name": c["name"], "info": c["info"], "goal": goal,
                    "extra": sorted(extra), "slow": bool(it.get("slow")), "trim_in": t_in, "trim_out": t_out,
                    "label": str(it.get("label") or "")[:40]})
    return out


def _song(body):
    sid = body.get("song")
    if not sid:
        return None
    s = state["songs"].get(sid)
    if not s:
        raise ValueError("The song is no longer loaded. Choose it again.")
    return s


def _opts(body):
    o = body.get("opts") or {}
    style = o.get("style", "rocket-league")
    look = None
    if str(style).startswith("custom:"):
        saved = load_settings().get("looks", {}).get(style[7:])
        if not saved:
            raise ValueError("That custom look was deleted. Pick another look.")
        look = engine.custom_look(saved.get("knobs", {}), saved.get("base", "clean"))
    elif style not in engine.STYLES:
        raise ValueError("unknown look")
    layout = o.get("layout", "zoom")
    if layout not in ("zoom", "fit", "facecam"):
        raise ValueError("unknown layout")
    facecam = _box(o.get("facecam"))
    if layout == "facecam" and not facecam:
        raise ValueError("Draw a box around your webcam first (Style → 16:9 clips → Facecam on top).")
    platform = o.get("platform", "all")
    if platform not in engine.SAFE:
        raise ValueError("unknown platform")
    pos = o.get("watermark_pos", "top-left")
    if pos not in ("top-left", "top-right", "bottom-left"):
        pos = "top-left"
    img = str(o.get("watermark_image") or "")
    if img and (not os.path.isfile(img) or os.path.splitext(img)[1].lower() not in system.IMAGE_EXTS):
        raise ValueError("The logo image isn't there any more. Choose it again or remove it.")
    out = {"style": style, "look": look, "layout": layout,
           "beats_per_clip": int(o.get("beats_per_clip", 8)),
           "clip_volume": max(0.0, min(2.0, float(o.get("clip_volume", 0.5)))),
           "music_volume": max(0.0, min(2.0, float(o.get("music_volume", 1.0)))),
           "quality": "draft" if o.get("quality") == "draft" else "high",
           "platform": platform, "title": str(o.get("title") or "")[:60],
           "watermark_text": str(o.get("watermark_text") or "")[:40], "watermark_image": img or None,
           "watermark_pos": pos, "captions": bool(o.get("captions")),
           "caption_clean": o.get("caption_clean", True) is not False,
           "game": o.get("game") if o.get("game") in games.GAMES else games.DEFAULT, "facecam": facecam,
           "facecam_size": _frac(o.get("facecam_size"), engine.FACECAM["size"]),
           "game_zoom": _frac(o.get("game_zoom"), engine.FACECAM["zoom"]),
           "moment_fx": o.get("moment_fx", True) is not False, "punch_in": bool(o.get("punch_in")),
           "speed_ramp": bool(o.get("speed_ramp")), "impact_sound": bool(o.get("impact_sound")),
           "bleep": bool(o.get("bleep")),
           "gpu": prefs().get("gpu", True)}
    if out["beats_per_clip"] not in (4, 8, 16):
        raise ValueError("beats per clip must be 4, 8 or 16")
    if o.get("drop") is not None:
        out["drop"] = float(o["drop"])
    if (out["title"] or out["watermark_text"] or out["captions"]) and not system.has_filter("ass"):
        raise ValueError("This copy of FFmpeg can't draw text. Reinstall Kirinuki (it includes one that can).")
    return out


def remember_goals(items):
    goals = load_settings().get("goals", {})
    for it in items:
        c = state["clips"].get(it.get("id"))
        if c and it.get("goal") is not None:
            goals[c["path"]] = round(float(it["goal"]), 2)
    if len(goals) > 2000:                     # keep the file small
        goals = dict(list(goals.items())[-2000:])
    save_settings({"goals": goals})


# ------------------------------------------------------------------ captions
SWEARS = ("fuck", "shit", "bitch", "cunt", "dick", "pussy", "bastard", "asshole", "motherfuck", "nigg", "fag",
          "whore", "slut", "cock", "damn")


def clean_word(w):
    low = w.lower()
    for s in SWEARS:
        if s in low:
            core = "".join(ch for ch in w if ch.isalnum())
            return w.replace(core, core[:1] + "*" * max(2, len(core) - 1)) if core else w
    return w


def is_swear(w):
    """The speech model writes some swears as "f***" itself; the rest are found by SWEARS."""
    return "*" in w or clean_word(w) != w


def attach_words(clips, opts, progress=None):
    """Put the spoken words on each clip (transcribing the ones not done yet), for captions
    and for bleeping swears. Each word is marked "swear" when it is one."""
    if not (opts.get("captions") or opts.get("bleep")):
        return
    for i, c in enumerate(clips):
        if progress:
            progress(f"Listening for speech in clip {i + 1} of {len(clips)}…")
        words = [dict(w, swear=is_swear(w["text"])) for w in captions.words(c["path"])]
        if opts.get("caption_clean", True):
            words = [dict(w, text=clean_word(w["text"])) for w in words]
        c["words"] = words


# ------------------------------------------------------------------ jobs (queue)
def _check_ready(opts):
    missing = system.missing_tools()
    if missing:
        raise ValueError("Missing required tools: " + ", ".join(missing) + ". Reinstall Kirinuki.")
    if opts.get("captions") and not captions.model_ready():
        raise ValueError("Captions need the speech model first. Click “Download” next to Captions.")
    if opts.get("bleep") and not captions.model_ready():
        raise ValueError("Bleeping swears needs the speech model first. Click “Download” next to it.")


def build_items(mode, clips, song, opts, body, out_dir):
    plat = opts.get("platform", "all")
    suffix = "" if plat in ("all", "shorts") else f" ({engine.SAFE[plat]['label']})"
    if mode == "montage":
        if not song:
            raise ValueError("Choose a song for the montage.")
        engine.plan_montage(clips, song, opts)              # fail fast with a clear message
        name = engine.safe_name(body.get("name"), "Montage")
        return [{"kind": "montage", "label": name, "out": engine.unique_path(out_dir, name + suffix)}]
    if mode == "singles":
        return [{"kind": "single", "label": c["name"], "clip": c,
                 "out": engine.unique_path(out_dir, os.path.splitext(c["name"])[0] + " short" + suffix)}
                for c in clips]
    if mode == "enhance":
        return [{"kind": "enhance", "label": c["name"], "clip": c,
                 "out": engine.unique_path(out_dir, os.path.splitext(c["name"])[0] + " enhanced" + suffix)}
                for c in clips]
    raise ValueError("unknown mode")


def start_job(body):
    mode = body.get("mode")
    clips = _clip_list(body.get("clips") or [])
    if not clips:
        raise ValueError("Add at least one clip.")
    song = _song(body)
    opts = _opts(body)
    _check_ready(opts)
    out_dir = os.path.abspath(os.path.expanduser(str(body.get("out") or "").strip() or system.default_output_dir()))
    try:
        os.makedirs(out_dir, exist_ok=True)
    except OSError as e:
        raise ValueError(f"Can't save to {out_dir}: {e.strerror}. Choose another folder.") from e
    if not os.access(out_dir, os.W_OK):
        raise ValueError("Kirinuki isn't allowed to save in that folder. Choose another one.")
    remember_goals(body.get("clips") or [])
    items = build_items(mode, clips, song, opts, body, out_dir)
    for it in items:
        it.update(state="waiting", progress=0.0, detail="", video=None, started_at=None, finished_at=None)
    label = items[0]["label"] if mode == "montage" else \
        f"{len(items)} {'Short' if mode == 'singles' else 'enhanced clip'}{'s' if len(items) > 1 else ''}"
    job = {"id": secrets.token_hex(5), "label": label, "status": "queued", "running": False, "cancel": False,
           "mode": mode, "items": items, "out": out_dir, "created": time.time(), "started": None,
           "finished": None, "plan": None, "detail": "", "snapshot": body.get("snapshot"),
           "_ctx": (clips, song, opts)}
    with lock:
        ahead = sum(1 for j in state["queue"] if j["status"] in ("queued", "running"))
        state["queue"].append(job)
    wake.set()
    return {"ok": True, "id": job["id"], "ahead": ahead}


def _worker():
    while True:
        wake.wait(5)
        wake.clear()
        while True:
            with lock:
                job = next((j for j in state["queue"] if j["status"] == "queued"), None)
                if job:
                    job["status"], job["running"], job["started"] = "running", True, time.time()
            if not job:
                break
            run_job(job)


def run_job(job):
    clips, song, opts = job.pop("_ctx")
    log.info("job start: mode=%s clips=%d out=%s", job["mode"], len(clips), job["out"])
    song_path = song["path"] if song else None
    try:
        try:
            attach_words(clips, opts, lambda msg: job.update(detail=msg))
        except Exception as e:  # noqa: BLE001
            for it in job["items"]:
                it["state"], it["detail"] = "failed", f"Captions failed: {e}"
            return
        job["detail"] = ""
        by_id = {c["id"]: c for c in clips}
        for it in job["items"]:
            if job["cancel"]:
                it["state"], it["detail"] = "cancelled", "Stopped"
                continue
            it["state"], it["started_at"] = "working", time.time()

            def prog(x, it=it):
                it["progress"] = round(x, 4)

            try:
                if it["kind"] == "montage":
                    _, plan = engine.render_montage(clips, song_path, song, opts, it["out"], prog,
                                                    lambda: job["cancel"])
                    job["plan"] = plan
                    held = sum(1 for s in plan["slots"] if s["notes"])
                    it["detail"] = f"{engine.fmt_time(plan['total'])} long, {len(clips)} clips"
                    if held:
                        it["detail"] += f" · {held} clip{'s' if held > 1 else ''} with a note"
                    length = plan["total"]
                else:
                    c = by_id.get(it["clip"]["id"], it["clip"])
                    if it["kind"] == "enhance":
                        engine.render_enhanced(c, opts, it["out"], prog, lambda: job["cancel"])
                    else:
                        engine.render_single(c, song_path, song, opts, it["out"], prog, lambda: job["cancel"])
                    length = engine.effective(c)[0]["duration"]
                    it["detail"] = engine.fmt_time(length) + " long" + (", enhanced" if it["kind"] == "enhance" else "")
                limit = engine.SAFE[opts.get("platform", "all")]["max_len"]
                if length > limit + 0.5:
                    it["detail"] += f" · longer than {engine.SAFE[opts.get('platform', 'all')]['label']} " \
                                    f"allows ({engine.fmt_time(limit)})"
                it["state"] = "done"
                it["video"] = register_media(it["out"])
                add_history(job, it, length)
            except engine.Cancelled:
                it["state"], it["detail"] = "cancelled", "Stopped"
            except engine.RenderError as e:
                it["state"], it["detail"] = "failed", str(e)[:600]
                log.error("render failed: %s | %s", e, getattr(e, "raw", ""))
            except Exception as e:  # noqa: BLE001
                it["state"], it["detail"] = "failed", f"Unexpected error: {e}"[:600]
                log.error("render crashed:\n%s", traceback.format_exc())
            it["finished_at"] = time.time()
    finally:
        for it in job["items"]:
            it.pop("clip", None)
        states = {it["state"] for it in job["items"]}
        job["status"] = "cancelled" if job["cancel"] else "failed" if states == {"failed"} else "done"
        job["running"], job["finished"] = False, time.time()
        state["last_seen"] = time.time()


def cancel_job(jid):
    with lock:
        for j in state["queue"]:
            if j["id"] == jid or (jid is None and j["status"] == "running"):
                if j["status"] == "queued":
                    j["status"] = "cancelled"
                    for it in j["items"]:
                        it["state"], it["detail"] = "cancelled", "Removed from the queue"
                    j.pop("_ctx", None)
                j["cancel"] = True


def _public_job(job):
    return {k: v for k, v in job.items() if k not in ("cancel", "_ctx", "snapshot")} | {
        "items": [{k: v for k, v in it.items() if k != "clip"} for it in job["items"]]}


def queue_status():
    with lock:
        q = [j for j in state["queue"]]
        # forget finished jobs beyond the latest 10
        done = [j for j in q if j["status"] not in ("queued", "running")]
        for j in done[:-10]:
            state["queue"].remove(j)
        q = list(state["queue"])
    return [_public_job(j) for j in q]


def busy():
    return any(j["status"] in ("queued", "running") for j in state["queue"]) or \
        bool(state["preview"] and state["preview"]["state"] == "working")


# ------------------------------------------------------------------ preview
def start_preview(body):
    old = state["preview"]
    if old and old["state"] == "working":
        old["cancel"] = True
    mode = body.get("mode")
    clips = _clip_list(body.get("clips") or [])
    if not clips:
        raise ValueError("Add at least one clip.")
    song = _song(body)
    opts = dict(_opts(body), preview=True, quality="draft")
    if opts.get("captions") and not captions.model_ready():
        opts["captions"] = False
    if opts.get("bleep") and not captions.model_ready():
        opts["bleep"] = False
    if mode != "montage":
        pick = body.get("clip")
        clips = [next((c for c in clips if c["id"] == pick), clips[0])]
    elif not song:
        raise ValueError("Choose a song to preview the montage.")
    pv = {"id": secrets.token_hex(4), "state": "working", "progress": 0.0, "video": None, "error": None,
          "cancel": False, "detail": "Making a quick preview…"}
    state["preview"] = pv
    out = os.path.join(_cache_dir("previews"), f"preview-{pv['id']}.mp4")

    def run():
        try:
            for f in os.listdir(_cache_dir("previews")):
                if f.startswith("preview-") and f != os.path.basename(out):
                    try:
                        os.remove(os.path.join(_cache_dir("previews"), f))
                    except OSError:
                        pass
            attach_words(clips, opts)

            def prog(x):
                pv["progress"] = round(x, 3)

            cancel = lambda: pv["cancel"]  # noqa: E731
            if mode == "montage":
                engine.render_montage(clips, song["path"], song, opts, out, prog, cancel)
            elif mode == "enhance":
                engine.render_enhanced(clips[0], opts, out, prog, cancel)
            else:
                engine.render_single(clips[0], song and song["path"], song, opts, out, prog, cancel)
            pv.update(state="done", video=register_media(out), progress=1.0)
        except engine.Cancelled:
            pv["state"] = "cancelled"
        except Exception as e:  # noqa: BLE001
            pv.update(state="failed", error=str(e)[:500])
            log.error("preview failed: %s", e)

    threading.Thread(target=run, daemon=True).start()
    return {"ok": True, "id": pv["id"]}


# ------------------------------------------------------------------ history
def _history_path():
    return os.path.join(system.data_dir(), "history.json")


_history_lock = threading.Lock()


def load_history():
    try:
        with open(_history_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _save_history(items):
    tmp = _history_path() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(items[:HISTORY_MAX], fh)
    os.replace(tmp, _history_path())


def add_history(job, it, length):
    hid = secrets.token_hex(5)
    thumb = os.path.join(_cache_dir("history"), hid + ".jpg")
    try:
        engine.thumbnail(it["out"], min(1.0, length / 2), thumb)
    except Exception:  # noqa: BLE001
        pass
    entry = {"id": hid, "out": it["out"], "label": it["label"], "mode": job["mode"], "created": time.time(),
             "length": round(length, 2), "thumb": thumb if os.path.exists(thumb) else None,
             "snapshot": job.get("snapshot")}
    with _history_lock:
        items = load_history()
        items.insert(0, entry)
        _save_history(items)


def history_public():
    out = []
    for h in load_history():
        exists = os.path.isfile(h["out"])
        out.append({k: v for k, v in h.items() if k != "thumb"} | {
            "exists": exists, "video": register_media(h["out"]) if exists else None,
            "thumb": register_media(h["thumb"]) if h.get("thumb") and os.path.isfile(h["thumb"]) else None,
            "name": os.path.basename(h["out"])})
    return out


def remove_history(hid):
    with _history_lock:
        _save_history([h for h in load_history() if h["id"] != hid])


def history_entry(hid):
    return next((h for h in load_history() if h["id"] == hid), None)


# ------------------------------------------------------------------ projects
def save_project(body):
    data = body.get("data")
    if not isinstance(data, dict):
        raise ValueError("Nothing to save.")
    path = str(body.get("path") or "")
    if not path or body.get("save_as"):
        start = os.path.dirname(path) if path else folders().get("project")
        picked = system.pick("save-project", "Save your project", start)
        if not picked:
            return {"cancelled": True}
        path = picked[0]
    if not path.lower().endswith(system.PROJECT_EXT):
        path += system.PROJECT_EXT
    doc = {"kirinuki_project": 1, "app_version": __version__, "saved": time.time(), **data}
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(doc, fh, indent=1)
    os.replace(tmp, path)
    _remember_project(path)
    return {"path": path, "name": os.path.splitext(os.path.basename(path))[0]}


def open_project(body):
    path = str(body.get("path") or "")
    if not path:
        picked = system.pick("project", "Open a project", folders().get("project"))
        if not picked:
            return {"cancelled": True}
        path = picked[0]
    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except FileNotFoundError as e:
        raise ValueError("That project file isn't there any more.") from e
    except (OSError, ValueError) as e:
        raise ValueError("That file isn't a Kirinuki project (or it's damaged).") from e
    if not isinstance(doc, dict) or "kirinuki_project" not in doc:
        raise ValueError("That file isn't a Kirinuki project.")
    _remember_project(path)
    missing = [c.get("path") for c in doc.get("clips") or [] if not os.path.isfile(str(c.get("path")))]
    if doc.get("song") and not os.path.isfile(doc["song"]):
        missing.append(doc["song"])
    return {"path": path, "name": os.path.splitext(os.path.basename(path))[0], "data": doc,
            "missing": [os.path.basename(m) for m in missing if m]}


def _remember_project(path):
    recent = [p for p in load_settings().get("recent_projects", []) if p != path]
    save_settings({"recent_projects": ([path] + recent)[:8],
                   "folders": dict(folders(), project=os.path.dirname(path))})


# ------------------------------------------------------------------ dropped files
def _imports_dir():
    p = os.path.join(system.data_dir(), "imports")
    os.makedirs(p, exist_ok=True)
    return p


def import_path(name, size):
    name = os.path.basename(str(name)).strip() or "file"
    name = "".join(ch for ch in name if ch not in '<>:"/\\|?*' and ord(ch) >= 32)[:120] or "file"
    key = hashlib.sha1(f"{name}|{size}".encode()).hexdigest()[:10]
    return os.path.join(_imports_dir(), key, name)


def classify(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == system.PROJECT_EXT:
        return "project"
    if ext in system.IMAGE_EXTS:
        return "image"
    if ext in system.AUDIO_EXTS:
        return "song"
    if ext in system.VIDEO_EXTS:
        return "clip"
    return None


# ------------------------------------------------------------------ http
RANGE_RE = re.compile(r"bytes=(\d*)-(\d*)")


class Handler(BaseHTTPRequestHandler):
    server_version = "Kirinuki"
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _headers(self, code, ctype, length, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if ctype.startswith("text/html"):
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'unsafe-inline'; "
                             "style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self'")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()

    def _send(self, code, body, ctype="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        self._headers(code, ctype, len(data))
        self.wfile.write(data)

    def _host_ok(self):
        return self.headers.get("Host", "") == f"127.0.0.1:{self.server.server_port}"

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, {"error": "forbidden"})
        url = urllib.parse.urlsplit(self.path)
        q0 = urllib.parse.parse_qs(url.query)
        if url.path == "/oauth/callback" or (url.path == "/" and "state" in q0 and "t" not in q0):
            ok, msg = youtube.finish_connect(q0)
            page = (f"<!doctype html><meta charset=utf-8><title>Kirinuki</title><body style=\"font:16px "
                    f"system-ui;padding:40px;background:#0b0d12;color:#f2f4f8\"><h2>{'✓' if ok else '✕'} "
                    f"{_html(msg)}</h2><p>You can close this tab and go back to Kirinuki.</p>")
            return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
        if url.path == "/":
            with open(os.path.join(system.web_dir(), "index.html"), "rb") as fh:
                html = fh.read()
            theme = load_settings().get("theme")
            if theme in THEMES:
                html = html.replace(b'data-saved-theme=""', f'data-saved-theme="{theme}"'.encode(), 1)
            return self._send(200, html, "text/html; charset=utf-8")
        if url.path == "/media":
            q = urllib.parse.parse_qs(url.query)
            if not secrets.compare_digest((q.get("t") or [""])[0], TOKEN):
                return self._send(403, {"error": "forbidden"})
            path = state["media"].get((q.get("id") or [""])[0])
            if not path or not os.path.isfile(path):
                return self._send(404, {"error": "not found"})
            state["last_seen"] = time.time()
            return self._send_file(path)
        self._send(404, {"error": "not found"})

    def _send_file(self, path):
        size = os.path.getsize(path)
        ctype = mimetypes.guess_type(path)[0] or "application/octet-stream"
        start, end = 0, size - 1
        m = RANGE_RE.match(self.headers.get("Range", "") or "")
        code = 200
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                if m.group(2):
                    end = min(int(m.group(2)), size - 1)
            else:                                    # suffix range: last N bytes
                start = max(0, size - int(m.group(2)))
            if start > end:
                self._headers(416, "text/plain", 0, {"Content-Range": f"bytes */{size}"})
                return
            code = 206
        extra = {"Accept-Ranges": "bytes"}
        if code == 206:
            extra["Content-Range"] = f"bytes {start}-{end}/{size}"
        self._headers(code, ctype, end - start + 1, extra)
        try:
            with open(path, "rb") as fh:
                fh.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = fh.read(min(1 << 20, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass                                     # the browser stopped reading: normal when seeking

    def do_POST(self):
        if not self._host_ok() or not secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN):
            return self._send(403, {"error": "forbidden"})
        state["last_seen"] = time.time()
        route = self.path.split("?")[0]
        if route == "/api/upload":
            return self._upload()
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n < 2_000_000 else {}
            self._send(200, self.route(route, body))
        except engine.PlanError as e:
            self._send(200, {"error": str(e), "fixes": e.fixes})
        except (ValueError, KeyError, TypeError, RuntimeError) as e:
            self._send(200, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            log.error("api error:\n%s", traceback.format_exc())
            self._send(500, {"error": f"Unexpected error: {e}"})

    def _upload(self):
        """A file dropped on the window: the browser can't tell us its path, so it sends the bytes."""
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
        name = (q.get("name") or ["file"])[0]
        try:
            size = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            size = 0
        if size <= 0 or size > UPLOAD_MAX or not classify(name):
            self.close_connection = True
            return self._send(200, {"error": f"{name}: Kirinuki can't use this kind of file."})
        dest = import_path(name, size)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".part"
        try:
            with open(tmp, "wb") as fh:
                left = size
                while left > 0:
                    chunk = self.rfile.read(min(1 << 20, left))
                    if not chunk:
                        raise ConnectionError("upload interrupted")
                    fh.write(chunk)
                    left -= len(chunk)
                    state["last_seen"] = time.time()
            os.replace(tmp, dest)
        except Exception as e:  # noqa: BLE001
            try:
                os.remove(tmp)
            except OSError:
                pass
            self.close_connection = True
            return self._send(200, {"error": f"{name}: couldn't copy it in ({e})."})
        self._send(200, {"path": dest, "kind": classify(dest)})

    def route(self, route, body):
        if route == "/api/ping":
            return {"ok": True}
        if route == "/api/info":
            return info()
        if route == "/api/settings":
            return update_settings(body)
        if route == "/api/pick":
            kind = body.get("kind")
            prompts = {"clips": "Choose your clips", "song": "Choose a song", "image": "Choose your logo image",
                       "folder": "Choose where to save your Shorts", "project": "Open a project",
                       "watch": "Choose the folder your clips are saved to"}
            if kind not in prompts:
                raise ValueError("unknown picker")
            start = body.get("start") or folders().get(kind)
            paths = system.pick("folder" if kind == "watch" else kind, prompts[kind], start)
            if paths and kind != "watch":
                where = paths[0] if kind == "folder" else os.path.dirname(paths[0])
                save_settings({"folders": dict(folders(), **{kind: where})})
            return {"paths": paths}
        if route == "/api/clips":
            items = (body.get("paths") or [])[:200]
            d = _detect_opts(body)

            def one(it):
                p = it.get("path") if isinstance(it, dict) else it
                part = it.get("part") if isinstance(it, dict) else None
                try:
                    return add_clip(str(p), d, part), None
                except (ValueError, RuntimeError, TypeError, IndexError) as e:
                    return None, friendly_clip_error(str(p), e)

            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(one, items))
            return {"clips": [c for c, _ in results if c], "errors": [e for _, e in results if e]}
        if route == "/api/redetect":
            return redetect(body)
        if route == "/api/highlights":
            return find_highlights(body)
        if route == "/api/watch":
            return watch_status()
        if route == "/api/song":
            return {"song": add_song(str(body["path"]))}
        if route == "/api/upload-check":
            p = import_path(body.get("name"), int(body.get("size") or 0))
            return {"path": p if os.path.isfile(p) and os.path.getsize(p) == int(body.get("size") or -1) else None,
                    "kind": classify(p)}
        if route == "/api/plan":
            song = _song(body)
            clips = _clip_list(body.get("clips") or [])
            if not song or not clips:
                return {"plan": None}
            return {"plan": engine.plan_montage(clips, song, _opts(body))}
        if route == "/api/goals":
            remember_goals(body.get("clips") or [])
            return {"ok": True}
        if route == "/api/start":
            return start_job(body)
        if route == "/api/status":
            pv = state["preview"]
            return {"queue": queue_status(),
                    "preview": pv and {k: v for k, v in pv.items() if k != "cancel"}}
        if route == "/api/cancel":
            cancel_job(body.get("id"))
            return {"ok": True}
        if route == "/api/queue/clear":
            with lock:
                state["queue"] = [j for j in state["queue"] if j["status"] in ("queued", "running")]
            return {"ok": True}
        if route == "/api/preview":
            return start_preview(body)
        if route == "/api/preview/cancel":
            if state["preview"]:
                state["preview"]["cancel"] = True
            return {"ok": True}
        if route == "/api/history":
            return {"history": history_public()}
        if route == "/api/history/remove":
            remove_history(str(body.get("id")))
            return {"ok": True}
        if route == "/api/project/save":
            return save_project(body)
        if route == "/api/project/open":
            return open_project(body)
        if route == "/api/demo":
            clips, song = demo.ensure()
            return {"clips": clips, "song": song}
        if route == "/api/captions":
            if body.get("download"):
                captions.download_model()
            return captions.status()
        if route == "/api/words":
            c = state["clips"].get(body.get("id"))
            if not c:
                raise ValueError("That clip isn't loaded.")
            if not captions.model_ready():
                return {"words": None}
            w = captions.words(c["path"])
            if body.get("clean", True):
                w = [dict(x, text=clean_word(x["text"])) for x in w]
            return {"words": w}
        if route == "/api/update":
            action = body.get("action")
            if action == "check":
                updater.check(load_settings().get("skip_version"))
            elif action == "install":
                return updater.install(lambda: _shutdown(self.server))
            elif action == "skip":
                upd = updater.state["available"]
                if upd:
                    save_settings({"skip_version": upd["version"]})
                    upd["skipped"] = True
            return {"update": updater.state["available"], **{k: v for k, v in updater.state.items()
                                                             if k != "available"}}
        if route == "/api/youtube":
            action = body.get("action")
            if action == "connect":
                url = youtube.connect_url(state["base"])
                system.open_url(url)
                return {"url": url}
            if action == "disconnect":
                youtube.disconnect()
            if action == "verify":
                return youtube.verify()
            if action == "upload":
                path = _history_path_for(body)
                uid = youtube.start_upload(path, body.get("title"), body.get("description"),
                                           body.get("tags") or [], body.get("privacy", "private"))
                return {"upload": uid, **youtube.status()}
            return youtube.status()
        if route == "/api/reveal":
            path = str(body.get("path") or "")
            if os.path.exists(path):
                system.reveal(path)
            return {"ok": True}
        if route == "/api/quit":
            threading.Thread(target=_shutdown, args=(self.server,), daemon=True).start()
            return {"ok": True}
        raise KeyError("unknown endpoint")


def _history_path_for(body):
    h = history_entry(str(body.get("history") or ""))
    if not h:
        raise ValueError("That video isn't in your render history.")
    return h["out"]


def _html(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


# ------------------------------------------------------------------ settings
def _settings_path():
    return os.path.join(system.data_dir(), "settings.json")


def load_settings():
    try:
        with open(_settings_path(), encoding="utf-8") as fh:
            data = json.load(fh)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


_settings_lock = threading.Lock()


def save_settings(changes):
    with _settings_lock:
        data = load_settings()
        data.update(changes)
        tmp = _settings_path() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(tmp, _settings_path())


def prefs():
    saved = load_settings().get("prefs") or {}
    return {k: (saved[k] if saved.get(k) in allowed else allowed[0]) for k, allowed in PREFS.items()}


def folders():
    f = load_settings().get("folders") or {}
    return {k: v for k, v in f.items() if isinstance(v, str) and os.path.isdir(v)}


def update_settings(body):
    changes = {}
    if "theme" in body:
        if body["theme"] not in THEMES:
            raise ValueError("unknown theme")
        changes["theme"] = body["theme"]
    if "last" in body:
        if not isinstance(body["last"], dict) or len(json.dumps(body["last"])) > 400_000:
            raise ValueError("invalid settings")
        changes["last"] = body["last"]
    if isinstance(body.get("prefs"), dict):
        p = prefs()
        for k, v in body["prefs"].items():
            if k in PREFS and v in PREFS[k]:
                p[k] = v
        changes["prefs"] = p
    if isinstance(body.get("window"), dict):
        w = body["window"]
        try:
            changes["window"] = {k: int(w[k]) for k in ("w", "h", "x", "y") if k in w}
        except (TypeError, ValueError):
            pass
    if "watch_folder" in body:
        f = body["watch_folder"]
        if f and not os.path.isdir(str(f)):
            raise ValueError("That folder isn't there.")
        changes["watch_folder"] = str(f) if f else None
    if "template" in body:                              # save or delete a template
        tps = load_settings().get("templates", {})
        tp = body["template"]
        if tp.get("delete"):
            tps.pop(str(tp["delete"]), None)
        else:
            tid = str(tp.get("id") or secrets.token_hex(4))
            name = str(tp.get("name") or "My template").strip()[:40] or "My template"
            data = tp.get("data") if isinstance(tp.get("data"), dict) else {}
            if len(json.dumps(data)) > 20_000:
                raise ValueError("That template is too big.")
            tps[tid] = {"name": name, "data": data}
            save_settings({"templates": tps})
            return {"ok": True, "id": tid, "templates": tps}
        save_settings({"templates": tps})
        return {"ok": True, "templates": tps}
    if "look" in body:                                  # save or delete a custom look
        looks = load_settings().get("looks", {})
        lk = body["look"]
        if lk.get("delete"):
            looks.pop(str(lk["delete"]), None)
        else:
            lid = str(lk.get("id") or secrets.token_hex(4))
            name = str(lk.get("name") or "My look").strip()[:30] or "My look"
            base = lk.get("base") if lk.get("base") in engine.STYLES else "clean"
            knobs = {k: lk.get("knobs", {}).get(k) for k in list(engine.LOOK_KNOBS) + ["vignette"]}
            looks[lid] = {"name": name, "base": base, "knobs": knobs}
            changes["looks"] = looks
            save_settings(changes)
            return {"ok": True, "id": lid, "looks": looks}
        changes["looks"] = looks
    if changes:
        save_settings(changes)
    return {"ok": True, "looks": load_settings().get("looks", {})}


def info():
    settings = load_settings()
    return {"version": __version__, "app": APP_NAME, "missing": system.missing_tools(),
            "platform": "windows" if system.IS_WIN else "mac" if system.IS_MAC else "linux",
            "update": updater.state["available"], "last": settings.get("last"),
            "default_out": system.default_output_dir(), "prefs": prefs(), "folders": folders(),
            "styles": {k: v["label"] for k, v in engine.STYLES.items()},
            "looks": settings.get("looks", {}), "knobs": engine.LOOK_KNOBS,
            "games": games.public(), "long_clip": games.LONG_CLIP, "templates": settings.get("templates", {}),
            "watch_folder": settings.get("watch_folder"),
            "preset_knobs": {k: preset_knobs(k) for k in engine.STYLES},
            "platforms": {k: {kk: v[kk] for kk in ("label", "top", "bottom", "left", "right", "max_len")}
                          for k, v in engine.SAFE.items()},
            "features": {"text": system.has_filter("ass"), "captions": captions.status(),
                         "gpu": engine._hw["name"] if engine._hw["checked"] else None,
                         "youtube": youtube.configured(), "update_repo": bool(updater.UPDATE_REPO),
                         "app_window": bool(system.app_browser())},
            "youtube": youtube.status() if youtube.configured() else None,
            "recent_projects": [p for p in settings.get("recent_projects", []) if os.path.isfile(p)],
            "history_count": len(load_history()), "window": settings.get("window")}


def preset_knobs(key):
    g, fx = engine.STYLES[key]["grade"], engine.STYLES[key]["fx"]
    return {"contrast": g["contrast"], "saturation": g["saturation"], "brightness": g["brightness"],
            "warmth": g["teal_orange"], "sharpen": g["sharpen"], "grain": g.get("grain", 0),
            "zoom": fx["zoom_amount"], "flash": fx["flash"], "shake": fx["shake_px"], "vignette": g["vignette"]}


# ------------------------------------------------------------------ lifecycle
def _url_file():
    return os.path.join(system.data_dir(), "running.url")


def _shutdown(server):
    time.sleep(0.3)
    try:
        os.remove(_url_file())
    except OSError:
        pass
    server.shutdown()


def _watchdog(server):
    while True:
        time.sleep(30)
        if not busy() and time.time() - state["last_seen"] > IDLE_LIMIT \
                and updater.state["phase"] not in ("downloading", "verifying", "installing"):
            log.info("idle for %d min, quitting", IDLE_LIMIT // 60)
            _shutdown(server)
            return
        checked = updater.state["checked_at"] or 0
        if prefs().get("auto_update") and time.time() - checked > updater.CHECK_EVERY:
            updater.check(load_settings().get("skip_version"))


def _startup_checks():
    if prefs().get("auto_update"):
        updater.check(load_settings().get("skip_version"))
    engine.hardware_encoder()


def _clean_work():
    shutil.rmtree(os.path.join(system.data_dir(), "work"), ignore_errors=True)
    upd = os.path.join(system.data_dir(), "updates")
    if os.path.isdir(upd):                       # leftovers of an earlier update (not one in progress)
        for f in os.listdir(upd):
            p = os.path.join(upd, f)
            try:
                if time.time() - os.path.getmtime(p) > 600:
                    shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
            except OSError:
                pass


def already_running():
    try:
        with open(_url_file(), encoding="utf-8") as fh:
            url = fh.read().strip()
        base, token = url.split("/?t=")
        req = urllib.request.Request(base + "/api/ping", data=b"{}", method="POST",
                                     headers={"X-Token": token, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=1.5) as r:
            return url if r.status == 200 else None
    except Exception:  # noqa: BLE001 - any failure means "not running"
        return None


def open_ui(url):
    if prefs().get("own_window"):
        system.open_app_window(url, load_settings().get("window"))
    else:
        system.open_url(url)


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        # browsers open spare connections and drop them; that's not worth a traceback
        import sys
        if isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            return
        super().handle_error(request, client_address)

    def server_bind(self):
        # HTTPServer.server_bind() looks up the machine's network name (getfqdn), which can
        # stall or trigger a macOS network prompt. A localhost-only server doesn't need it.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


def make_server():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = Server(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    state["base"] = f"http://127.0.0.1:{port}"
    return server, f"http://127.0.0.1:{port}/?t={TOKEN}"


def main(open_browser=True):
    _setup_logging()
    url = already_running()
    if url:
        if open_browser:
            open_ui(url)
        return 0
    _clean_work()
    server, url = make_server()
    state["server"] = server
    with open(_url_file(), "w", encoding="utf-8") as fh:
        fh.write(url)
    log.info("%s %s started at %s; tools: %s", APP_NAME, __version__, url.split("/?")[0],
             {n: system.find_tool(n) for n in system.TOOL_NAMES})
    threading.Thread(target=_watchdog, args=(server,), daemon=True).start()
    threading.Thread(target=_watcher, daemon=True).start()
    threading.Thread(target=_startup_checks, daemon=True).start()
    threading.Thread(target=_worker, daemon=True).start()
    if open_browser:
        open_ui(url)
    else:
        try:
            print(url, flush=True)
        except Exception:  # noqa: BLE001
            pass
    try:
        server.serve_forever()
    finally:
        try:
            os.remove(_url_file())
        except OSError:
            pass
    return 0
