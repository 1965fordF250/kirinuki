"""Captions: speech in a clip -> timed words, with whisper.cpp running on this computer.

The speech model (~57 MB) isn't shipped with the app. It's downloaded once, the first time
someone turns captions on, checked against its SHA-256 and kept in the data folder.
Transcripts are cached per clip, so each clip is only listened to once.
"""
import hashlib
import json
import os
import threading
import urllib.request

import numpy as np

from . import __version__, system

MODEL = {
    "name": "ggml-base-q5_1.bin",
    "url": "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-base-q5_1.bin",
    "sha256": "422f1ae452ade6f30a004d7e5c6a43195e4433bc370bf23fac9cc591f01a8898",
    "size": 59707625,
}
SR = 16000

state = {"downloading": False, "progress": 0.0, "error": None}
_lock = threading.Lock()
_model = None


def available():
    """Is the speech engine part of this build?"""
    try:
        import pywhispercpp.model  # noqa: F401  (import check only)
        return True
    except Exception:  # noqa: BLE001
        return False


def model_path():
    d = os.path.join(system.data_dir(), "models")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, MODEL["name"])


def model_ready():
    p = model_path()
    return os.path.isfile(p) and os.path.getsize(p) == MODEL["size"]


def status():
    return {"available": available(), "ready": model_ready(), "size_mb": round(MODEL["size"] / 1e6),
            **state}


def download_model():
    """Fetch the speech model in the background (no-op if present or already downloading)."""
    with _lock:
        if state["downloading"] or model_ready():
            return
        state.update(downloading=True, progress=0.0, error=None)
    threading.Thread(target=_download, daemon=True).start()


def _download():
    dest = model_path()
    tmp = dest + ".part"
    try:
        req = urllib.request.Request(MODEL["url"], headers={"User-Agent": f"Kirinuki/{__version__}"})
        h = hashlib.sha256()
        got = 0
        with urllib.request.urlopen(req, timeout=30) as r, open(tmp, "wb") as fh:
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                fh.write(chunk)
                h.update(chunk)
                got += len(chunk)
                state["progress"] = min(0.999, got / MODEL["size"])
        if h.hexdigest() != MODEL["sha256"]:
            raise ValueError("the download was damaged (checksum mismatch). Try again.")
        os.replace(tmp, dest)
        state["progress"] = 1.0
    except Exception as e:  # noqa: BLE001
        state["error"] = f"Couldn't download the speech model: {e}"
        try:
            os.remove(tmp)
        except OSError:
            pass
    finally:
        state["downloading"] = False


def _load():
    global _model
    if _model is None:
        from pywhispercpp.model import Model
        _model = Model(model_path(), redirect_whispercpp_logs_to=None, print_progress=False,
                       print_realtime=False, n_threads=max(2, min(8, (os.cpu_count() or 4) - 1)))
    return _model


def _audio(path):
    p = system.run([system.tool("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(SR),
                    "-af", "highpass=f=80,lowpass=f=7500", "-f", "f32le", "-"], binary=True)
    return np.frombuffer(p.stdout, dtype=np.float32).copy()


def _cache_file(path):
    st = os.stat(path)
    key = hashlib.sha1(f"{os.path.abspath(path)}|{st.st_size}|{int(st.st_mtime)}|{MODEL['name']}".encode()).hexdigest()
    d = os.path.join(system.data_dir(), "cache", "words")
    os.makedirs(d, exist_ok=True)
    return os.path.join(d, key[:20] + ".json")


_run_lock = threading.Lock()


def spread(t0, t1, text):
    """Words of one spoken phrase, timed across it in proportion to their length.

    Whisper's phrase timings hold up under game noise and music; its per-word timings don't."""
    ws = [w for w in text.strip().split() if w and not w.startswith(("[", "(", "*", "\u266a"))]
    ws = [w for w in ws if any(ch.isalnum() for ch in w)]
    if not ws or t1 <= t0:
        return []
    weight = [len(w) + 2 for w in ws]
    span, total, t, out = t1 - t0, sum(weight), t0, []
    for w, k in zip(ws, weight):
        d = span * k / total
        out.append({"t0": round(t, 2), "t1": round(t + d, 2), "text": w})
        t += d
    return out


def words(path):
    """[{t0, t1, text}] for every spoken word in the clip (seconds), cached."""
    cache = _cache_file(path)
    if os.path.exists(cache):
        try:
            with open(cache, encoding="utf-8") as fh:
                return json.load(fh)
        except (OSError, ValueError):
            pass
    if not model_ready():
        raise RuntimeError("The speech model isn't downloaded yet.")
    x = _audio(path)
    out = []
    if len(x) > SR // 2:
        with _run_lock:                          # one transcription at a time keeps memory low
            segs = _load().transcribe(x, suppress_blank=True, no_context=True)
        for s in segs:
            out += spread(s.t0 / 100, s.t1 / 100, s.text)
    with open(cache, "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    return out
