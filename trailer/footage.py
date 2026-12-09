"""Real product footage for the trailer, made by Kirinuki's own engine.

    python trailer/footage.py

Writes into output/trailer/:
    montage.mp4 + montage.json   a Rocket League montage cut to the trailer music, with the
                                 first goal on the drop at 0:30, a title card, goal text,
                                 captions and a channel name
    enhanced.mp4                 the "Enhance only" version of the raw clip
    text1.mp4                    clip 1 as a Short with title, goal text, captions, @channel
    look-<style>.mp4             clip 4 in every look (same timing, so they can be swapped)
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
from kirinuki import beats, captions, engine, server  # noqa: E402

CLIPS_DIR = os.path.join(ROOT, "test-clips", "Shorts")
OUT = os.path.join(ROOT, "output", "trailer")
SONG = os.path.join(OUT, "Kirinuki Theme.wav")
MONTAGE_CLIPS = ["1.mp4", "2.mp4", "3.mp4", "4.mp4", "5.mp4", "20.mp4"]
RAW_CLIP = "3.mp4"
DROP = 30.0
LABELS = {"1.mp4": "1v3 clutch", "3.mp4": "Calculated", "5.mp4": "No way", "20.mp4": "What a play"}
CHANNEL = "@kirinuki"
TEXT_CLIP = ("1.mp4", 5.6, 10.4)          # title, then the goal with "Oh, what a boy" on it
LOOK_CLIP = ("9.mp4", 3.1, 9.1)           # bright daytime stadium, goal 3.0 s in
LOOKS = ["rocket-league", "valorant", "fortnite", "cinematic", "vhs", "custom"]
CUSTOM = {"contrast": 1.25, "saturation": 1.6, "brightness": 0.0, "warmth": -0.3, "sharpen": 0.5, "grain": 6,
          "zoom": 0.35, "flash": 0.9, "shake": 24, "vignette": True}


def clip(name, goals):
    path = os.path.join(CLIPS_DIR, name)
    info = engine.probe(path)
    goal = goals.get(name)
    if goal is None:
        goal, _ = engine.detect_goal(path, info["duration"])
    words = [dict(w, text=server.clean_word(w["text"])) for w in captions.words(path)]
    return {"path": path, "name": name, "info": info, "goal": float(goal), "slow": False,
            "label": LABELS.get(name, ""), "words": words}


def main():
    with open(os.path.join(CLIPS_DIR, "goals.json")) as fh:
        goals = json.load(fh)
    song = beats.analyse(SONG)
    opts = {"style": "rocket-league", "layout": "zoom", "beats_per_clip": 4, "drop": DROP,
            "clip_volume": 0.5, "music_volume": 1.0, "quality": "high", "platform": "shorts",
            "title": "Best goals this week", "watermark_text": CHANNEL, "captions": True}
    only = sys.argv[1:]
    if not only or "text" in only:
        name, a, b = TEXT_CLIP
        c = dict(clip(name, goals), trim_in=a, trim_out=b)
        engine.render_single(c, None, None, {"style": "rocket-league", "quality": "high", "platform": "shorts",
                                             "title": "Best goals this week", "watermark_text": CHANNEL,
                                             "captions": True}, os.path.join(OUT, "text1.mp4"),
                             lambda x: None, lambda: False)
        print("text1 done")
    if not only or "looks" in only:
        name, a, b = LOOK_CLIP
        c = dict(clip(name, goals), trim_in=a, trim_out=b, label="", words=[])
        for key in LOOKS:
            o = {"quality": "high", "platform": "shorts"}
            if key == "custom":
                o["look"] = engine.custom_look(CUSTOM, "valorant")
            else:
                o["style"] = key
            engine.render_single(c, None, None, o, os.path.join(OUT, f"look-{key}.mp4"), lambda x: None, lambda: False)
            print("look", key)
    if only and "montage" not in only:
        return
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
