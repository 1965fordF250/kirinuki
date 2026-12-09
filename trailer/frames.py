"""Extract the video segments the trailer shows as 60 fps JPEG frames.

    python trailer/frames.py

Each source is listed with the clip time of its first frame; trailer/scenes.js asks for
frame round((clip_time - start) * 60) + 1.  Output: output/trailer/frames/<name>/00001.jpg ...
"""
import json
import os
import subprocess

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "output", "trailer", "frames")
CLIPS = os.path.join(ROOT, "test-clips", "Shorts")
TR = os.path.join(ROOT, "output", "trailer")

# name: (file, start, duration)
SOURCES = {
    "raw3": (os.path.join(CLIPS, "3.mp4"), 4.3, 6.2),
    "enh3": (os.path.join(TR, "enhanced.mp4"), 4.3, 6.2),
    "clip1": (os.path.join(CLIPS, "1.mp4"), 4.9, 4.2),
    "montage": (os.path.join(TR, "montage.mp4"), 0.9, 11.0),
}


def main():
    index = {}
    for name, (path, start, dur) in SOURCES.items():
        d = os.path.join(OUT, name)
        os.makedirs(d, exist_ok=True)
        subprocess.run(["/opt/homebrew/bin/ffmpeg", "-v", "error", "-y", "-ss", str(start), "-i", path, "-t", str(dur),
                        "-vf", "fps=60,scale=1080:1920:flags=lanczos", "-q:v", "2", os.path.join(d, "%05d.jpg")],
                       check=True)
        count = len([f for f in os.listdir(d) if f.endswith(".jpg")])
        index[name] = {"start": start, "count": count}
        print(name, count)
    with open(os.path.join(OUT, "index.json"), "w") as fh:
        json.dump(index, fh)


if __name__ == "__main__":
    main()
