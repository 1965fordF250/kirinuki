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


# ------------------------------------------------------------------ game packs and moments
from kirinuki import games  # noqa: E402


def test_expand_moments_splits_between_groups():
    c = clip(20.0, 5.0)
    c["extra"] = [12.0, 12.8]                 # 12 and 12.8 are one group
    out = engine.expand_moments([c])
    assert len(out) == 2
    a, b = out
    assert a["goal"] == 5.0 and b["goal"] == 12.0 and b["extra"] == [12.8]
    assert a["trim_out"] == pytest.approx(b["trim_in"]) and 5.0 < a["trim_out"] < 12.0
    assert a["_from"] == b["_from"] == 0
    assert engine.expand_moments(out) == out  # idempotent


def test_expand_moments_keeps_the_label_on_the_main_moment():
    c = clip(20.0, 14.0)
    c["extra"], c["label"] = [4.0], "ACE"
    out = engine.expand_moments([c])
    assert [x["goal"] for x in out] == [4.0, 14.0]
    assert [x.get("label") for x in out] == ["", "ACE"]


def test_bleep_spans_merge_and_clip():
    words = [{"t0": 1.0, "t1": 1.3, "swear": True}, {"t0": 1.32, "t1": 1.6, "swear": True},
             {"t0": 3.0, "t1": 3.2}, {"t0": 9.9, "t1": 10.5, "swear": True}]
    spans = engine.bleep_spans(words, 10.0)
    assert len(spans) == 2
    assert spans[0][0] == pytest.approx(0.96) and spans[0][1] == pytest.approx(1.64)
    assert spans[1][1] == 10.0


def test_audio_mix_adds_hits_and_bleeps():
    g = ";".join(engine.audio_mix("ca", 1, 20.0, {}, hits=[2.0, 5.5], hit_idx=2, bleeps=[(1.0, 1.4)]))
    assert "adelay=1980" in g and "adelay=5480" in g and "sine" in g and g.rstrip().endswith("[aout]")
    plain = ";".join(engine.audio_mix("ca", None, 20.0, {}))
    assert "sine" not in plain and "adelay" not in plain


def test_sound_moments_finds_each_burst():
    env = np.full(400, -40.0)                 # 20 s of quiet, three loud bursts
    for t in (4.0, 9.0, 15.0):
        i = int(t / 0.05)
        env[i:i + 15] = -12.0
    found = [t for t, _ in games.sound_moments(env, kind="burst")]
    assert len(found) == 3
    for want, got in zip((4.0, 9.0, 15.0), found):
        assert abs(got - (want - engine.REACTION_LAG)) < 0.3


def test_merge_trusts_the_kill_feed_time():
    out = games._merge([(5.0, 8.0), (12.0, 5.0)], [(5.6, 9.0), (20.0, 7.0)])
    assert out == [(5.6, 17.0), (12.0, 5.0), (20.0, 7.0)]


def test_every_game_pack_is_complete():
    for gid, g in games.GAMES.items():
        assert g["look"] in engine.STYLES, gid
        assert g["labels"] and g["word"]
        if g["feed"]:
            x, y, w, h = g["feed"]
            assert 0 <= x and x + w <= 1.001 and 0 <= y and y + h <= 1.001


def test_facecam_geometry():
    info = {"width": 1920, "height": 1080, "vertical": False}
    whole = engine.facecam_geometry({"size": 0.25, "zoom": 0.0}, info)
    assert whole == (480, 1440, 1080, 608)          # the whole 16:9 game at full width
    full = engine.facecam_geometry({"size": 0.25, "zoom": 1.0}, info)
    assert full[3] == 1440 and full[2] >= 2560       # fills the game area, sides cut off
    fc = engine.facecam_setup({"facecam": [0, 0, 0.3, 0.3], "facecam_size": 0.9, "game_zoom": -1})
    assert fc["size"] == engine.FACECAM_SIZE[1] and fc["zoom"] == 0.0
    assert engine.facecam_setup({"facecam": None}) is None
