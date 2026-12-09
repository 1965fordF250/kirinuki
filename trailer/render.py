"""Render trailer/scenes.html to video, frame by frame, with Chrome (Playwright).

    python trailer/render.py stills 1.5 6 9 ...      -> output/trailer/stills/t<time>.jpg
    python trailer/render.py video [workers]          -> output/trailer/video.mp4 (3840x2160, 60 fps, no audio)
"""
import functools
import http.server
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ProcessPoolExecutor

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output", "trailer")
FFMPEG = "/opt/homebrew/bin/ffmpeg"
FPS = 60
LENGTH = 56.0
SCALE = 2


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def serve():
    handler = functools.partial(Quiet, directory=ROOT)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}/trailer/scenes.html"


def open_page(p, url, tries=3):
    for attempt in range(tries):
        browser = p.chromium.launch(channel="chrome", args=["--disable-gpu-vsync", "--force-color-profile=srgb"])
        try:
            page = browser.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=SCALE)
            page.goto(url)
            page.wait_for_function("window.TRAILER_READY === true", timeout=240000)
            return browser, page
        except Exception as e:  # noqa: BLE001
            print(f"  page did not load (attempt {attempt + 1}): {e}".splitlines()[0], flush=True)
            browser.close()
    raise RuntimeError("trailer page would not load")


def frames_in(path):
    if not os.path.exists(path):
        return 0
    r = subprocess.run([FFMPEG.replace("ffmpeg", "ffprobe"), "-v", "error", "-count_packets", "-show_entries",
                        "stream=nb_read_packets", "-of", "csv=p=0", path], capture_output=True, text=True)
    try:
        return int(r.stdout.strip())
    except ValueError:
        return 0


def grab(page, t, kind="jpeg"):
    page.evaluate(f"renderAt({t:.6f})")
    if kind == "jpeg":
        return page.screenshot(type="jpeg", quality=94, animations="disabled", caret="hide")
    return page.screenshot(type="png", animations="disabled", caret="hide")


def stills(times):
    d = os.path.join(OUT, "stills")
    os.makedirs(d, exist_ok=True)
    srv, url = serve()
    with sync_playwright() as p:
        browser, page = open_page(p, url)
        for t in times:
            path = os.path.join(d, f"t{float(t):06.2f}.jpg")
            with open(path, "wb") as fh:
                fh.write(grab(page, float(t)))
            print(path)
        browser.close()
    srv.shutdown()


def _worker(args):
    idx, f0, f1, url = args
    part = os.path.join(OUT, "parts", f"part{idx:02d}.mp4")
    if frames_in(part) == f1 - f0:
        print(f"  worker {idx}: already done", flush=True)
        return part
    time.sleep(idx * 4)        # don't start every Chrome at once
    enc = subprocess.Popen([FFMPEG, "-v", "error", "-y", "-f", "image2pipe", "-framerate", str(FPS), "-c:v", "mjpeg",
                            "-i", "-", "-c:v", "libx264", "-preset", "medium", "-crf", "15", "-pix_fmt", "yuv420p",
                            "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                            "-r", str(FPS), part], stdin=subprocess.PIPE)
    with sync_playwright() as p:
        browser, page = open_page(p, url)
        t0 = time.time()
        for f in range(f0, f1):
            enc.stdin.write(grab(page, f / FPS))
            if (f - f0) % 120 == 0:
                done = f - f0 + 1
                print(f"  worker {idx}: {done}/{f1 - f0} frames, {done / (time.time() - t0):.1f} fps", flush=True)
        browser.close()
    enc.stdin.close()
    enc.wait()
    return part


def video(workers=4):
    os.makedirs(os.path.join(OUT, "parts"), exist_ok=True)
    srv, url = serve()
    total = int(round(LENGTH * FPS))
    step = -(-total // workers)
    jobs = [(i, i * step, min(total, (i + 1) * step), url) for i in range(workers)]
    with ProcessPoolExecutor(workers) as ex:
        parts = list(ex.map(_worker, jobs))
    srv.shutdown()
    lst = os.path.join(OUT, "parts", "list.txt")
    with open(lst, "w") as fh:
        fh.writelines(f"file '{p}'\n" for p in parts)
    out = os.path.join(OUT, "video.mp4")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c", "copy", out], check=True)
    print(out)


if __name__ == "__main__":
    if sys.argv[1] == "stills":
        stills(sys.argv[2:])
    else:
        video(int(sys.argv[2]) if len(sys.argv) > 2 else 4)
