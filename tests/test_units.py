"""Fast tests that need no media files (ffmpeg not required)."""
import numpy as np
import pytest

from kirinuki import beats, engine, updater


def fake_song(bpm=120.0, n=200, drop_index=40):
    bt = 60.0 / bpm
    return {"beats": [round(2.0 + i * bt, 4) for i in range(n)], "drop_index": drop_index,
            "drop": 2.0 + drop_index * bt, "bpm": bpm, "duration": 2.0 + n * bt}


def clip(duration, goal, slow=False, vertical=True):
    return {"path": "x.mp4", "goal": goal, "slow": slow,
            "info": {"duration": duration, "has_audio": True, "width": 1080 if vertical else 1920,
                     "height": 1920 if vertical else 1080, "vertical": vertical}}


def test_num_formatting():
    assert engine.num(2) == "2"
    assert engine.num(2.5) == "2.5"
    assert engine.num(0.123456) == "0.1235"


def test_plan_first_goal_lands_on_drop():
    song = fake_song()
    plan = engine.plan_montage([clip(10, 6), clip(10, 5)], song, {"beats_per_clip": 8})
    s0 = plan["slots"][0]
    assert abs(plan["music_start"] + s0["goal_at"] - song["drop"]) < 1e-6
    assert s0["goal_beat"] == 5
    assert abs(plan["total"] - (8 * 2 + engine.MONTAGE["outro_beats"]) * 0.5) < 1e-6


def test_plan_moves_goal_later_when_clip_ends_early():
    plan = engine.plan_montage([clip(10, 6), clip(4.0, 3.6), clip(10, 6)], fake_song(), {"beats_per_clip": 8})
    assert plan["slots"][1]["goal_beat"] > 5          # only 0.4 s after the goal
    assert plan["slots"][1]["goal_beat"] == 8       # latest beat: holds only 0.1 s


def test_plan_notes_short_build_up():
    plan = engine.plan_montage([clip(10, 0.5)], fake_song(), {"beats_per_clip": 8})
    assert plan["slots"][0]["notes"]                    # slot 1 can't move: it's the drop


def test_plan_rejects_song_too_short():
    with pytest.raises(ValueError):
        engine.plan_montage([clip(10, 5)] * 30, fake_song(n=60), {"beats_per_clip": 8})


def test_drop_override_snaps_to_beat():
    song = fake_song()
    plan = engine.plan_montage([clip(10, 6)], song, {"beats_per_clip": 8, "drop": 30.1})
    assert plan["drop"] == pytest.approx(30.0)


def test_beat_tracker_on_click_track():
    sr = beats.SR
    y = np.zeros(int(sr * 30), dtype=np.float32)
    bt = 60 / 128
    t = np.arange(int(0.05 * sr)) / sr
    click = (np.sin(2 * np.pi * 80 * t) * np.exp(-t * 60)).astype(np.float32)
    starts = np.arange(1.0, 29.0, bt)
    for s in starts:
        i = int(s * sr)
        y[i:i + len(click)] += click
    env, _ = beats.onset_envelope(y)
    period = beats.estimate_period(env, sr / beats.HOP)
    assert abs(60 * sr / beats.HOP / period - 128) < 2
    found = (beats.track_beats(env, period) * beats.HOP + beats.N_FFT // 2) / sr
    err = [np.min(np.abs(found - s)) for s in starts[2:-2]]
    assert np.median(err) < 0.045             # within ~2 frames at 60 fps


def test_safe_names():
    assert engine.safe_name('My: "Montage"?') == "My Montage"
    assert engine.safe_name("  ..  ") == "Montage"


def test_version_tuple():
    assert updater.version_tuple("v1.2.3") > updater.version_tuple("1.2")
    assert updater.version_tuple("0.1.0") == (0, 1, 0)
