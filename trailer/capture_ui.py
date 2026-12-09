"""Capture the real Kirinuki UI at high resolution for the trailer.

    python trailer/capture_ui.py

Runs the app against a scratch data folder (your own settings are not touched), loads
the trailer clips and soundtrack, and saves full-page screenshots (3x pixel density)
of each theme, a render in progress and a finished render, plus the positions of the
parts the trailer zooms into, to output/trailer/ui/.
"""
import json
import os
import subprocess
import sys
import time

from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output", "trailer", "ui")
DATA = os.path.join(ROOT, "output", "trailer", "capture-data")
CLIPS = os.path.join(ROOT, "test-clips", "Shorts")
NAMES = ["1.mp4", "2.mp4", "3.mp4", "4.mp4", "5.mp4", "20.mp4"]
SCALE = 3
SELECTORS = {"header": "header", "clips": "#clips", "clips_card": "#clips", "editor": "#editor-card",
             "video": "#video", "timeline": "#timeline", "song": "#song", "wave": "#wave",
             "plan": "#plan-wrap", "mode": "[data-opt=mode]", "render": "#render", "job": "#job",
             "themes": "[data-theme-btn=dark]", "planbar": "#plan", "wavecanvas": "#wave-canvas"}

BOOT = """
import os, sys
from kirinuki import system
P = os.environ["KIRINUKI_CAPTURE_DATA"]
os.makedirs(P, exist_ok=True)
system.data_dir = lambda: P
from kirinuki import server
server.main(open_browser=False)
"""


def stage():
    os.makedirs(DATA, exist_ok=True)
    with open(os.path.join(CLIPS, "goals.json")) as fh:
        goals = json.load(fh)
    paths = [os.path.join(CLIPS, n) for n in NAMES]
    last = {"clips": [{"path": p, "goal": goals[os.path.basename(p)], "slow": False} for p in paths],
            "song": os.path.join(ROOT, "output", "trailer", "Kirinuki Theme.wav"), "drop": 30.0,
            "opts": {"mode": "montage", "style": "rocket-league", "layout": "zoom", "beats_per_clip": 4,
                     "clip_volume": 0.5, "music_volume": 1.0, "quality": "draft"},
            "out": os.path.join(ROOT, "output", "trailer", "capture-renders"), "name": "Rocket League montage"}
    with open(os.path.join(DATA, "settings.json"), "w") as fh:
        json.dump({"theme": "blue", "last": last,
                   "goals": {p: goals[os.path.basename(p)] for p in paths}}, fh)


def rects(page):
    js = """(sels) => { const out = {};
      for (const [k, s] of Object.entries(sels)) { const el = document.querySelector(s); if (!el) continue;
        const r = el.getBoundingClientRect();
        out[k] = [r.left + scrollX, r.top + scrollY, r.width, r.height]; }
      out.page = [0, 0, document.documentElement.scrollWidth, document.documentElement.scrollHeight];
      return out; }"""
    return {k: [v * SCALE for v in r] for k, r in page.evaluate(js, SELECTORS).items()}


def tidy(page):
    """Show the app's default output folder instead of this computer's real path, and hide
    the player controls, so the shots are clean and carry no personal details."""
    page.evaluate("""() => { const o = document.querySelector('#out'); if (o) o.value = '~/Movies/Kirinuki';
        document.querySelectorAll('#job video').forEach((v) => v.removeAttribute('controls'));
        document.querySelectorAll('#job *').forEach((el) => { if (el.children.length === 0 && el.textContent.includes('/'))
            el.textContent = '~/Movies/Kirinuki'; }); }""")


def shoot(page, name, meta):
    tidy(page)
    h = page.evaluate("document.documentElement.scrollHeight")
    page.set_viewport_size({"width": 1320, "height": h})     # so the fixed gradient covers the page
    time.sleep(0.6)
    page.screenshot(path=os.path.join(OUT, name + ".png"))
    meta[name] = rects(page)
    page.set_viewport_size({"width": 1320, "height": 1000})


def main():
    os.makedirs(OUT, exist_ok=True)
    stage()
    env = dict(os.environ, KIRINUKI_CAPTURE_DATA=DATA)
    srv = subprocess.Popen([sys.executable, "-c", BOOT], cwd=os.path.join(ROOT, "src"), env=env,
                           stdout=subprocess.PIPE, text=True)
    try:
        url = None
        for line in srv.stdout:
            if line.startswith("http"):
                url = line.strip()
                break
        meta = {}
        with sync_playwright() as p:
            browser = p.chromium.launch(channel="chrome")
            ctx = browser.new_context(viewport={"width": 1320, "height": 1000}, device_scale_factor=SCALE, bypass_csp=True)
            page = ctx.new_page()
            page.goto(url)
            page.wait_for_function(
                "document.querySelectorAll('#clips > *').length >= 6 && "
                "!document.querySelector('#plan-wrap').classList.contains('hidden')", timeout=180000)
            page.evaluate("""async () => { const v = document.querySelector('#video'); v.muted = true; v.pause();
                v.currentTime = Math.max(0, S.clips[0].goal - 0.15);
                await new Promise((r) => v.addEventListener('seeked', r, { once: true })); }""")
            for theme in ("dark", "light", "blue"):
                page.click(f"[data-theme-btn={theme}]")
                time.sleep(1.2)
                shoot(page, theme, meta)
                print("captured", theme)

            # a montage render: once in progress, once finished
            page.click("#render")
            page.wait_for_function("(() => { const b = document.querySelector('#job .bar > div');"
                                   " return b && parseFloat(b.style.width) > 35; })()", timeout=180000)
            shoot(page, "render-progress", meta)
            page.wait_for_selector("#job video", timeout=600000)
            page.evaluate("""async () => { const v = document.querySelector('#job video'); v.muted = true; v.pause();
                v.currentTime = 1.6; await new Promise((r) => v.addEventListener('seeked', r, { once: true })); }""")
            time.sleep(0.5)
            shoot(page, "render-done", meta)
            page.set_viewport_size({"width": 1320, "height": page.evaluate("document.documentElement.scrollHeight")})
            meta["render-done"]["result_video"] = [v * SCALE for v in page.evaluate(
                "(() => { const r = document.querySelector('#job video').getBoundingClientRect();"
                " return [r.left + scrollX, r.top + scrollY, r.width, r.height]; })()")]
            print("captured render")
            browser.close()
        with open(os.path.join(OUT, "rects.json"), "w") as fh:
            json.dump(meta, fh, indent=1)
    finally:
        srv.terminate()


if __name__ == "__main__":
    main()
