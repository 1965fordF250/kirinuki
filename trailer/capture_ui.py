"""Capture the real Kirinuki UI at high resolution for the trailer.

    python trailer/capture_ui.py

Runs the app against a scratch data folder (your own settings are not touched), loads
the trailer clips and soundtrack (with a title, goal text, captions and a channel name
set), and saves full-page screenshots (3x pixel density) of each theme, a quick preview
with the safe zones and a render queue, and a finished render, plus the positions of the
parts the trailer zooms into, to output/trailer/ui/.
"""
import json
import os
import shutil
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
LABELS = {"1.mp4": "1v3 clutch", "3.mp4": "Calculated", "5.mp4": "No way", "20.mp4": "What a play"}
SELECTORS = {"header": "header", "clips": "#clips", "clips_card": "#clips", "editor": "#editor-card",
             "video": "#video", "timeline": "#timeline", "song": "#song", "wave": "#wave",
             "plan": "#plan-wrap", "mode": "[data-opt=mode]", "render": "#render", "queue": "#queue",
             "themes": "[data-theme-btn=dark]", "planbar": "#plan", "wavecanvas": "#wave-canvas",
             "update": "#update", "style": "#card-style", "looks": "#looks", "platform": "[data-opt=platform]",
             "textopts": "#text-opts", "make": "#card-make", "preview_btn": "#preview-btn",
             "preview_video": "#preview video", "result_video": "#result-box video", "preview_box": "#preview",
             "plat_shorts": "[data-opt=platform] [data-v=shorts]", "plat_tiktok": "[data-opt=platform] [data-v=tiktok]",
             "plat_reels": "[data-opt=platform] [data-v=reels]"}

BOOT = "from kirinuki import server\nserver.main(open_browser=False)\n"


def stage():
    shutil.rmtree(DATA, ignore_errors=True)
    os.makedirs(os.path.join(DATA, "models"), exist_ok=True)
    model = os.path.expanduser("~/Library/Application Support/Kirinuki/models/ggml-base-q5_1.bin")
    if os.path.exists(model):                       # captions need the speech model
        os.symlink(model, os.path.join(DATA, "models", os.path.basename(model)))
    with open(os.path.join(CLIPS, "goals.json")) as fh:
        goals = json.load(fh)
    paths = [os.path.join(CLIPS, n) for n in NAMES]
    last = {"clips": [{"path": p, "goal": goals[os.path.basename(p)], "slow": False,
                       "label": LABELS.get(os.path.basename(p), "")} for p in paths],
            "song": os.path.join(ROOT, "output", "trailer", "Kirinuki Theme.wav"), "drop": 30.0,
            "opts": {"mode": "montage", "style": "rocket-league", "layout": "zoom", "beats_per_clip": 4,
                     "clip_volume": 0.5, "music_volume": 1.0, "quality": "draft", "platform": "shorts",
                     "title": "Best goals this week", "captions": True, "watermark_text": "@kirinuki"},
            "out": os.path.join(ROOT, "output", "trailer", "capture-renders"), "name": "Rocket League montage"}
    with open(os.path.join(DATA, "settings.json"), "w") as fh:
        json.dump({"theme": "blue", "last": last, "prefs": {"tour_done": True, "safe_guides": True, "notify": False},
                   "looks": {"a1b2c3d4": {"name": "Neon", "base": "valorant",
                                          "knobs": {"contrast": 1.25, "saturation": 1.6, "vignette": True}}},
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
    """Show the app's default output folder instead of this computer's real path, hide the
    player controls and any toasts, so the shots are clean and carry no personal details."""
    page.evaluate("""() => { const o = document.querySelector('#out'); if (o) o.value = '~/Movies/Kirinuki';
        document.querySelectorAll('#result-box video, #preview video').forEach((v) => v.removeAttribute('controls'));
        document.querySelectorAll('#result-box *, #queue *').forEach((el) => { if (el.children.length === 0 && el.textContent.includes('/'))
            el.textContent = el.textContent.replace(/Saved in .*/, 'Saved in ~/Movies/Kirinuki'); });
        document.querySelector('#toast').classList.add('hidden'); }""")


def shoot(page, name, meta):
    tidy(page)
    h = page.evaluate("document.documentElement.scrollHeight")
    page.set_viewport_size({"width": 1320, "height": h})     # so the fixed gradient covers the page
    time.sleep(0.6)
    page.screenshot(path=os.path.join(OUT, name + ".png"))
    meta[name] = rects(page)
    page.set_viewport_size({"width": 1320, "height": 1000})


def seek(page, sel, t):
    page.evaluate("""async ([sel, t]) => { const v = document.querySelector(sel); v.muted = true; v.pause();
        if (v.readyState < 1) await new Promise((r) => v.addEventListener('loadedmetadata', r, { once: true }));
        v.currentTime = t; await new Promise((r) => v.addEventListener('seeked', r, { once: true })); }""", [sel, t])
    time.sleep(0.4)


def main():
    os.makedirs(OUT, exist_ok=True)
    stage()
    env = dict(os.environ, KIRINUKI_DATA_DIR=DATA, KIRINUKI_TOOLS_DIR=os.path.join(ROOT, "build", "tools"))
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
            # the update button, as it shows when a new version is out
            page.evaluate("showUpdateButton({version: '0.3.0'})")
            for theme in ("dark", "light", "blue"):
                page.click(f"[data-theme-btn={theme}]")
                time.sleep(1.2)
                shoot(page, theme, meta)
                print("captured", theme)

            # a quick preview with the safe zones, and two renders in the queue
            page.click("#preview-btn")
            page.wait_for_selector("#preview video", timeout=300000)
            seek(page, "#preview video", 2.2)
            page.click("#render")
            time.sleep(0.8)
            page.click("#render")
            page.wait_for_function("S.queue.some((j) => j.status === 'running' && j.items[0].progress > 0.15)"
                                   " && S.queue.some((j) => j.status === 'queued')", timeout=300000, polling=100)
            page.evaluate("poll()")
            time.sleep(0.3)
            shoot(page, "preview", meta)
            print("captured preview")

            # the finished render
            page.wait_for_selector("#result-box video", timeout=600000)
            page.evaluate("api('cancel', {id: S.queue.find((j) => j.status !== 'done').id}).then(poll)")
            time.sleep(1.5)
            page.evaluate("document.querySelector('#preview').classList.add('hidden')")
            seek(page, "#result-box video", 1.6)
            shoot(page, "render-done", meta)
            print("captured render")
            browser.close()
        with open(os.path.join(OUT, "rects.json"), "w") as fh:
            json.dump(meta, fh, indent=1)
    finally:
        srv.terminate()


if __name__ == "__main__":
    main()
