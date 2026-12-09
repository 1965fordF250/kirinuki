"""Extract the video segments the trailer shows as 60 fps JPEG frames.

    python trailer/frames.py                # every source
    python trailer/frames.py text1 montage  # just these

Each source is listed with the clip time of its first frame; trailer/scenes.js asks for
frame round((clip_time - start) * 60) + 1.  Output: output/trailer/frames/<name>/00001.jpg ...
"""
import json
import os
import shutil
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output", "trailer", "frames")
CLIPS = os.path.join(ROOT, "test-clips", "Shorts")
TR = os.path.join(ROOT, "output", "trailer")

LOOKS = ["rocket-league", "valorant", "fortnite", "cinematic", "vhs", "custom"]

# name: (file, start, duration[, width]) -- the looks are shown small, so they are kept small
SOURCES = {
    "raw3": (os.path.join(CLIPS, "3.mp4"), 4.3, 6.2),
    "enh3": (os.path.join(TR, "enhanced.mp4"), 4.3, 6.2),
    "clip1": (os.path.join(CLIPS, "1.mp4"), 4.9, 4.2),
    "montage": (os.path.join(TR, "montage.mp4"), 0.9, 11.0),
    "text1": (os.path.join(TR, "text1.mp4"), 0.0, 4.8),
    **{f"look-{k}": (os.path.join(TR, f"look-{k}.mp4"), 0.0, 6.0, 540) for k in LOOKS},
}


def main():
    index = {}
    only = sys.argv[1:]
    if only and os.path.exists(os.path.join(OUT, "index.json")):
        with open(os.path.join(OUT, "index.json")) as fh:
            index = json.load(fh)
    for name, (path, start, dur, *size) in SOURCES.items():
        if only and name not in only:
            continue
        w = size[0] if size else 1080
        shutil.rmtree(os.path.join(OUT, name), ignore_errors=True)
        d = os.path.join(OUT, name)
        os.makedirs(d, exist_ok=True)
        subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-y", "-ss", str(start), "-i", path, "-t", str(dur),
                        "-vf", f"fps=60,scale={w}:{w * 16 // 9}:flags=lanczos", "-q:v", "2", os.path.join(d, "%05d.jpg")],
                       check=True)
        count = len([f for f in os.listdir(d) if f.endswith(".jpg")])
        index[name] = {"start": start, "count": count}
        print(name, count)
    with open(os.path.join(OUT, "index.json"), "w") as fh:
        json.dump(index, fh)


if __name__ == "__main__":
    main()
