"""Local web app server.

Listens on 127.0.0.1 only. Every API call must carry the random per-launch token and a
matching Host header, so other websites can't drive it. Media (clip previews, thumbnails,
the song, finished videos) is served only for files the user picked or the app made.
The server opens the browser on start and quits after 15 idle minutes (never mid-render).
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

from . import APP_NAME, REPO, __version__, beats, engine, system

IDLE_LIMIT = 15 * 60
TOKEN = secrets.token_urlsafe(18)
THEMES = ("light", "dark", "blue")
log = logging.getLogger("kirinuki")

state = {"last_seen": time.time(), "job": None, "update": None,
         "clips": {}, "songs": {}, "media": {}}
lock = threading.Lock()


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
def add_clip(path):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise ValueError(f"File not found: {path}")
    st = os.stat(path)
    cid = _id(f"{path}|{st.st_size}|{int(st.st_mtime)}")
    with lock:
        if cid in state["clips"]:
            return state["clips"][cid]
    info = engine.probe(path)
    saved = load_settings().get("goals", {}).get(path)
    if saved is not None:
        goal, conf, how = float(saved), 1.0, "saved"
    else:
        goal, conf = engine.detect_goal(path, info["duration"])
        goal, conf, how = float(goal), float(conf), "auto"
    thumb = os.path.join(_cache_dir("thumbs"), cid + ".jpg")
    if not os.path.exists(thumb):
        engine.thumbnail(path, min(goal, info["duration"] - 0.1), thumb)
    playable = path
    ext = os.path.splitext(path)[1].lower()
    if ext not in (".mp4", ".m4v", ".mov") or info.get("vcodec") not in ("h264",):
        prev = os.path.join(_cache_dir("previews"), cid + ".mp4")
        if os.path.exists(prev) or engine.browser_preview(path, prev):
            playable = prev
    clip = {"id": cid, "path": path, "name": os.path.basename(path), "info": info,
            "goal": round(goal, 2), "confidence": round(conf, 2), "goal_source": how,
            "thumb": register_media(thumb) if os.path.exists(thumb) else None,
            "video": register_media(playable)}
    with lock:
        state["clips"][cid] = clip
    return clip


def add_song(path):
    path = os.path.abspath(os.path.expanduser(path))
    if not os.path.isfile(path):
        raise ValueError(f"File not found: {path}")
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
            "audio": register_media(path), **an}
    with lock:
        state["songs"][sid] = song
    return song


def _clip_list(items):
    """UI clip entries [{id, goal, slow}] -> engine clip dicts."""
    out = []
    for it in items:
        c = state["clips"].get(it.get("id"))
        if not c:
            raise ValueError("A clip is no longer loaded. Remove it and add it again.")
        goal = float(it.get("goal", c["goal"]))
        if not 0 <= goal <= c["info"]["duration"]:
            raise ValueError(f"The goal time for {c['name']} is outside the clip.")
        out.append({"path": c["path"], "name": c["name"], "info": c["info"], "goal": goal,
                    "slow": bool(it.get("slow"))})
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
    if style not in engine.STYLES:
        raise ValueError("unknown style")
    layout = o.get("layout", "zoom")
    if layout not in ("zoom", "fit"):
        raise ValueError("unknown layout")
    out = {"style": style, "layout": layout,
           "beats_per_clip": int(o.get("beats_per_clip", 8)),
           "clip_volume": max(0.0, min(2.0, float(o.get("clip_volume", 0.5)))),
           "music_volume": max(0.0, min(2.0, float(o.get("music_volume", 1.0)))),
           "quality": "draft" if o.get("quality") == "draft" else "high"}
    if out["beats_per_clip"] not in (4, 8, 16):
        raise ValueError("beats per clip must be 4, 8 or 16")
    if o.get("drop") is not None:
        out["drop"] = float(o["drop"])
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


# ------------------------------------------------------------------ jobs
def start_job(body):
    with lock:
        if state["job"] and state["job"]["running"]:
            raise ValueError("A render is already running.")
    missing = system.missing_tools()
    if missing:
        raise ValueError("Missing required tools: " + ", ".join(missing))
    mode = body.get("mode")
    clips = _clip_list(body.get("clips") or [])
    if not clips:
        raise ValueError("Add at least one clip.")
    song = _song(body)
    opts = _opts(body)
    out_dir = os.path.abspath(os.path.expanduser(str(body.get("out") or "").strip() or system.default_output_dir()))
    os.makedirs(out_dir, exist_ok=True)
    remember_goals(body.get("clips") or [])
    if mode == "montage":
        if not song:
            raise ValueError("Choose a song for the montage.")
        engine.plan_montage(clips, song, opts)              # fail fast with a clear message
        name = engine.safe_name(body.get("name"), "Montage")
        items = [{"kind": "montage", "label": name, "out": engine.unique_path(out_dir, name)}]
    elif mode == "singles":
        items = [{"kind": "single", "label": c["name"], "clip": c,
                  "out": engine.unique_path(out_dir, os.path.splitext(c["name"])[0] + " short")}
                 for c in clips]
    elif mode == "enhance":
        items = [{"kind": "enhance", "label": c["name"], "clip": c,
                  "out": engine.unique_path(out_dir, os.path.splitext(c["name"])[0] + " enhanced")}
                 for c in clips]
    else:
        raise ValueError("unknown mode")
    for it in items:
        it.update(state="waiting", progress=0.0, detail="", video=None, started_at=None, finished_at=None)
    job = {"running": True, "cancel": False, "mode": mode, "items": items, "out": out_dir,
           "started": time.time(), "finished": None, "plan": None}
    with lock:
        state["job"] = job
    threading.Thread(target=run_job, args=(job, clips, song, opts), daemon=True).start()
    return {"ok": True}


def run_job(job, clips, song, opts):
    log.info("job start: mode=%s clips=%d out=%s", job["mode"], len(clips), job["out"])
    song_path = song["path"] if song else None
    try:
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
                elif it["kind"] == "enhance":
                    engine.render_enhanced(it["clip"], opts, it["out"], prog, lambda: job["cancel"])
                    it["detail"] = engine.fmt_time(it["clip"]["info"]["duration"]) + " long, enhanced"
                else:
                    engine.render_single(it["clip"], song_path, song, opts, it["out"], prog,
                                         lambda: job["cancel"])
                    it["detail"] = engine.fmt_time(it["clip"]["info"]["duration"]) + " long"
                it["state"] = "done"
                it["video"] = register_media(it["out"])
            except engine.Cancelled:
                it["state"], it["detail"] = "cancelled", "Stopped"
            except engine.RenderError as e:
                it["state"], it["detail"] = "failed", str(e)[:600]
                log.error("render failed: %s", e)
            except Exception as e:  # noqa: BLE001
                it["state"], it["detail"] = "failed", f"Unexpected error: {e}"[:600]
                log.error("render crashed:\n%s", traceback.format_exc())
            it["finished_at"] = time.time()
    finally:
        for it in job["items"]:
            it.pop("clip", None)
        job["running"], job["finished"] = False, time.time()
        state["last_seen"] = time.time()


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
        try:
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}") if n < 2_000_000 else {}
            self._send(200, self.route(self.path.split("?")[0], body))
        except (ValueError, KeyError, TypeError) as e:
            self._send(200, {"error": str(e)})
        except Exception as e:  # noqa: BLE001
            log.error("api error:\n%s", traceback.format_exc())
            self._send(500, {"error": f"Unexpected error: {e}"})

    def route(self, route, body):
        if route == "/api/ping":
            return {"ok": True}
        if route == "/api/info":
            settings = load_settings()
            return {"version": __version__, "app": APP_NAME, "missing": system.missing_tools(),
                    "platform": "windows" if system.IS_WIN else "mac" if system.IS_MAC else "linux",
                    "update": state["update"], "repo": REPO, "last": settings.get("last"),
                    "default_out": system.default_output_dir(),
                    "styles": {k: v["label"] for k, v in engine.STYLES.items()}}
        if route == "/api/settings":
            changes = {}
            if "theme" in body:
                if body["theme"] not in THEMES:
                    raise ValueError("unknown theme")
                changes["theme"] = body["theme"]
            if "last" in body:
                if not isinstance(body["last"], dict) or len(json.dumps(body["last"])) > 200_000:
                    raise ValueError("invalid settings")
                changes["last"] = body["last"]
            if changes:
                save_settings(changes)
            return {"ok": True}
        if route == "/api/pick":
            kind = body.get("kind")
            if kind not in ("clips", "song", "folder"):
                raise ValueError("unknown picker")
            prompts = {"clips": "Choose your clips", "song": "Choose a song",
                       "folder": "Choose where to save your Shorts"}
            return {"paths": system.pick(kind, prompts[kind], body.get("start"))}
        if route == "/api/clips":
            paths = [str(p) for p in (body.get("paths") or [])[:200]]

            def one(p):
                try:
                    return add_clip(p), None
                except (ValueError, RuntimeError) as e:
                    return None, f"{os.path.basename(p)}: {e}"

            with ThreadPoolExecutor(4) as pool:
                results = list(pool.map(one, paths))
            return {"clips": [c for c, _ in results if c], "errors": [e for _, e in results if e]}
        if route == "/api/song":
            return {"song": add_song(str(body["path"]))}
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
            return {"job": _public_job()}
        if route == "/api/cancel":
            if state["job"]:
                state["job"]["cancel"] = True
            return {"ok": True}
        if route == "/api/reveal":
            path = str(body.get("path") or "")
            if os.path.exists(path):
                system.reveal(path)
            return {"ok": True}
        if route == "/api/quit":
            threading.Thread(target=_shutdown, args=(self.server,), daemon=True).start()
            return {"ok": True}
        raise KeyError("unknown endpoint")


def _public_job():
    job = state["job"]
    if not job:
        return None
    return {k: v for k, v in job.items() if k != "cancel"} | {
        "items": [{k: v for k, v in it.items() if k != "clip"} for it in job["items"]]}


# ------------------------------------------------------------------ updates and settings
def version_tuple(v):
    parts = []
    for p in str(v).lstrip("vV").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple((parts + [0, 0, 0])[:3])


def check_for_update():
    """Ask GitHub for the latest release (only when a repository is configured)."""
    if not REPO:
        return
    try:
        req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/releases/latest",
                                     headers={"User-Agent": f"Kirinuki/{__version__}",
                                              "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=6) as r:
            data = json.loads(r.read().decode("utf-8"))
        latest = data.get("tag_name", "")
        if version_tuple(latest) > version_tuple(__version__):
            state["update"] = {"version": latest.lstrip("vV"),
                               "url": data.get("html_url") or f"https://github.com/{REPO}/releases/latest"}
    except Exception as e:  # noqa: BLE001 - offline etc.
        log.info("update check skipped: %s", e)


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
        job = state["job"]
        if not (job and job["running"]) and time.time() - state["last_seen"] > IDLE_LIMIT:
            log.info("idle for %d min, quitting", IDLE_LIMIT // 60)
            _shutdown(server)
            return


def _clean_work():
    shutil.rmtree(os.path.join(system.data_dir(), "work"), ignore_errors=True)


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


class Server(ThreadingHTTPServer):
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
    return server, f"http://127.0.0.1:{port}/?t={TOKEN}"


def main(open_browser=True):
    _setup_logging()
    url = already_running()
    if url:
        if open_browser:
            system.open_url(url)
        return 0
    _clean_work()
    server, url = make_server()
    with open(_url_file(), "w", encoding="utf-8") as fh:
        fh.write(url)
    log.info("%s %s started at %s; tools: %s", APP_NAME, __version__, url.split("/?")[0],
             {n: system.find_tool(n) for n in system.TOOL_NAMES})
    threading.Thread(target=_watchdog, args=(server,), daemon=True).start()
    threading.Thread(target=check_for_update, daemon=True).start()
    if open_browser:
        system.open_url(url)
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
