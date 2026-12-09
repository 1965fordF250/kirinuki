"""Real product footage for the trailer, made by Kirinuki's own engine.

    python trailer/footage.py

Writes into output/trailer/:
    montage.mp4 + montage.json   a Rocket League montage cut to the trailer music,
                                 with the first goal on the drop at 0:30
    enhanced.mp4                 the "Enhance only" version of the raw clip
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from kirinuki import beats, engine  # noqa: E402

CLIPS_DIR = os.path.join(ROOT, "test-clips", "Shorts")
OUT = os.path.join(ROOT, "output", "trailer")
SONG = os.path.join(OUT, "Kirinuki Theme.wav")
MONTAGE_CLIPS = ["1.mp4", "2.mp4", "3.mp4", "4.mp4", "5.mp4", "20.mp4"]
RAW_CLIP = "3.mp4"
DROP = 30.0


def clip(name, goals):
    path = os.path.join(CLIPS_DIR, name)
    info = engine.probe(path)
    goal = goals.get(name)
    if goal is None:
        goal, _ = engine.detect_goal(path, info["duration"])
    return {"path": path, "name": name, "info": info, "goal": float(goal), "slow": False}


def main():
    with open(os.path.join(CLIPS_DIR, "goals.json")) as fh:
        goals = json.load(fh)
    song = beats.analyse(SONG)
    opts = {"style": "rocket-league", "layout": "zoom", "beats_per_clip": 4, "drop": DROP,
            "clip_volume": 0.5, "music_volume": 1.0, "quality": "high"}
    clips = [clip(n, goals) for n in MONTAGE_CLIPS]
    out = os.path.join(OUT, "montage.mp4")
    _, plan = engine.render_montage(clips, SONG, song, opts, out, lambda x: None, lambda: False)
    with open(os.path.join(OUT, "montage.json"), "w") as fh:
        json.dump({"music_start": plan["music_start"], "total": plan["total"],
                   "slots": plan["slots"], "beat": plan["beat"]}, fh, indent=1, default=float)
    print("montage", round(plan["music_start"], 3), round(plan["total"], 3))

    raw = clip(RAW_CLIP, goals)
    engine.render_enhanced(raw, {"style": "rocket-league", "quality": "high"},
                           os.path.join(OUT, "enhanced.mp4"), lambda x: None, lambda: False)
    print("enhanced done")


if __name__ == "__main__":
    main()
