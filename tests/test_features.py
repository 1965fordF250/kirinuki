"""Tests for the 0.2 features that need no media files."""
import json
import os
import urllib.parse

import pytest

from kirinuki import captions, engine, server, updater, youtube


def fake_song(bpm=120.0, n=200, drop_index=40):
    bt = 60.0 / bpm
    return {"beats": [round(2.0 + i * bt, 4) for i in range(n)], "drop_index": drop_index,
            "drop": 2.0 + drop_index * bt, "bpm": bpm, "duration": 2.0 + n * bt}


def clip(duration, goal, **kw):
    return {"path": "x.mp4", "goal": goal, "info": {"duration": duration, "has_audio": True, "width": 1080,
                                                     "height": 1920, "vertical": True}, **kw}


@pytest.fixture(autouse=True)
def data_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("KIRINUKI_DATA_DIR", str(tmp_path / "data"))
    return tmp_path / "data"


# ------------------------------------------------------------------ engine
def test_trim_shifts_goal_and_duration():
    info, goal, a, b = engine.effective(clip(10, 6, trim_in=2, trim_out=8))
    assert (a, b) == (2, 8) and info["duration"] == 6 and goal == 4
    info, goal, a, b = engine.effective(clip(10, 6))
    assert (a, b, goal) == (0, 10, 6)
    assert engine.clip_input(clip(10, 6))[-2:] == ["-i", os.path.abspath("x.mp4")]
    assert engine.clip_input(clip(10, 6, trim_in=2, trim_out=8))[:4] == ["-ss", "2", "-t", "6"]


def test_plan_error_offers_fixes():
    song = fake_song(n=60, drop_index=40)
    with pytest.raises(engine.PlanError) as e:
        engine.plan_montage([clip(10, 6)] * 3, song, {"beats_per_clip": 8})
    labels = [f["label"] for f in e.value.fixes]
    assert labels, "a too-short song should come with ways out"
    # every fix should actually produce a plan
    for f in e.value.fixes:
        clips, opts = [clip(10, 6)] * 3, {"beats_per_clip": 8}
        if "beats_per_clip" in f["set"]:
            opts["beats_per_clip"] = f["set"]["beats_per_clip"]
        if "drop" in f["set"]:
            opts["drop"] = f["set"]["drop"]
        if "keep_clips" in f["set"]:
            clips = clips[:f["set"]["keep_clips"]]
        assert engine.plan_montage(clips, song, opts)["total"] > 0, f["label"]


def test_fit_text_wraps_long_titles():
    size, text = engine.fit_text("BEST GOALS THIS WEEK", 810, 124)
    assert "\\N" in text and size > 100
    assert engine.fit_text("GG", 810, 124) == (124, "GG")
    size, text = engine.fit_text("SUPERCALIFRAGILISTICEXPIALIDOCIOUS", 810, 124)
    assert "\\N" not in text and size < 60


def test_custom_look_clamps_values():
    look = engine.custom_look({"contrast": 99, "saturation": -5, "grain": "x", "vignette": True}, "vhs")
    lo, hi = engine.LOOK_KNOBS["contrast"]
    assert look["grade"]["contrast"] == hi
    assert look["grade"]["saturation"] == engine.LOOK_KNOBS["saturation"][0]
    assert look["grade"]["vignette"]
    assert look["grade"].get("extra"), "keeps the base look's extras (VHS scanlines)"


def test_every_look_builds_a_filter():
    for key in engine.STYLES:
        f = engine.grade_filter(engine.STYLES[key]["grade"])
        assert "eq=" in f or "colorbalance" in f or f, key


def test_ass_script_has_text_inside_safe_area():
    cv = engine.FULL
    opts = {"title": "Best goals", "watermark_text": "@me", "platform": "tiktok", "captions": True}
    words = [{"t0": 0.5, "t1": 0.8, "text": "what"}, {"t0": 0.8, "t1": 1.1, "text": "a"}, {"t0": 1.1, "t1": 1.6, "text": "save"}]
    ass = engine.ass_script(opts, cv, 10.0, [(3.0, "1v3 clutch")], words)
    assert "BEST GOALS" in ass and "1V3 CLUTCH" in ass and "@me" in ass
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass
    z = engine.SAFE["tiktok"]
    for line in ass.splitlines():
        if line.startswith("Dialogue:") and "\\pos(" in line:
            x, y = (float(v) for v in line.split("\\pos(")[1].split(")")[0].split(","))
            assert z["left"] <= x <= cv.w - z["right"] and z["top"] <= y <= cv.h - z["bottom"], line


def test_preview_canvas_is_half_size():
    assert engine.canvas({"preview": True}) is engine.PREVIEW
    assert (engine.PREVIEW.w, engine.PREVIEW.h, engine.PREVIEW.fps) == (540, 960, 30)
    assert engine.canvas({}) is engine.FULL


def test_friendly_errors():
    assert "space" in engine.friendly_error("No space left on device", 1).lower()
    assert "moved or deleted" in engine.friendly_error("x.mp4: No such file or directory", 1)


# ------------------------------------------------------------------ captions
def test_spread_words_over_phrase():
    w = captions.spread(1.0, 3.0, " what a save [Music] ")
    assert [x["text"] for x in w] == ["what", "a", "save"]
    assert w[0]["t0"] == 1.0 and abs(w[-1]["t1"] - 3.0) < 0.02
    assert all(a["t1"] <= b["t0"] + 1e-6 for a, b in zip(w, w[1:]))
    assert captions.spread(2, 1, "x") == [] and captions.spread(0, 1, "♪ ♪") == []


def test_caption_phrases_split_on_gaps_and_length():
    ws = [{"t0": i * 0.3, "t1": i * 0.3 + 0.25, "text": t} for i, t in enumerate("one two three four".split())]
    ws.append({"t0": 5.0, "t1": 5.3, "text": "later"})
    ph = engine.caption_phrases(ws)
    assert [len(p) for p in ph] == [3, 1, 1]


def test_swear_words_hidden():
    assert server.clean_word("fucking") == "f******"
    assert server.clean_word("Shit!") == "S***!"
    assert server.clean_word("nice") == "nice"


# ------------------------------------------------------------------ server helpers
def test_song_rights_guess():
    assert server.song_rights("NCS - Fade.mp3", {})["level"] == "ok"
    released = server.song_rights("song.mp3", {"artist": "Big Artist", "album": "Hits", "tsrc": "USUM71234567"})
    assert released["level"] == "warn" and "Big Artist" in released["text"]
    assert server.song_rights("my track.wav", {})["level"] == "unknown"


def test_import_paths_keep_the_name(data_dir):
    p = server.import_path("../../evil:name?.mp4", 123)
    assert os.path.basename(p) == "evilname.mp4"
    assert os.path.dirname(os.path.dirname(p)) == os.path.join(str(data_dir), "imports")
    assert server.import_path("a.mp4", 1) != server.import_path("a.mp4", 2)
    assert server.classify("x.MOV") == "clip" and server.classify("y.mp3") == "song"
    assert server.classify("logo.png") == "image" and server.classify("p.kirinuki") == "project"
    assert server.classify("notes.txt") is None


def test_settings_prefs_are_validated():
    server.update_settings({"prefs": {"text_size": 1.3, "sound": "loud", "bogus": 1}})
    p = server.prefs()
    assert p["text_size"] == 1.3 and p["sound"] is True and "bogus" not in p


def test_custom_looks_saved_and_deleted():
    r = server.update_settings({"look": {"name": "Neon", "base": "valorant", "knobs": {"contrast": 1.4}}})
    assert r["looks"][r["id"]]["name"] == "Neon"
    body = {"opts": {"style": "custom:" + r["id"]}}
    assert server._opts(body)["look"]["grade"]["contrast"] == 1.4
    server.update_settings({"look": {"delete": r["id"]}})
    with pytest.raises(ValueError):
        server._opts(body)


def test_project_round_trip(tmp_path):
    data = {"clips": [{"path": str(tmp_path / "missing.mp4"), "goal": 3}], "song": None, "opts": {"style": "vhs"}}
    saved = server.save_project({"data": data, "path": str(tmp_path / "My edit")})
    assert saved["path"].endswith("My edit.kirinuki")
    opened = server.open_project({"path": saved["path"]})
    assert opened["data"]["opts"]["style"] == "vhs" and opened["missing"] == ["missing.mp4"]
    (tmp_path / "bad.kirinuki").write_text("{}")
    with pytest.raises(ValueError):
        server.open_project({"path": str(tmp_path / "bad.kirinuki")})
    assert saved["path"] in server.load_settings()["recent_projects"]


# ------------------------------------------------------------------ updater
def test_checksum_lookup():
    sums = "abc123  Kirinuki-0.2.0-macOS-arm64.dmg\nDEF456 *Kirinuki-0.2.0-Windows-x64-Setup.exe\n"
    assert updater.expected_sha(sums, "Kirinuki-0.2.0-Windows-x64-Setup.exe") == "def456"
    assert updater.expected_sha(sums, "other") is None


def test_pick_assets_for_this_computer(monkeypatch):
    monkeypatch.setattr(updater, "asset_suffix", lambda: "-macOS-arm64.dmg")
    rel = {"assets": [{"name": "Kirinuki-0.2.0-macOS-x86_64.dmg"}, {"name": "Kirinuki-0.2.0-macOS-arm64.dmg"},
                      {"name": "SHA256SUMS.txt"}, {"name": "ffmpeg-src.tar.xz"}]}
    inst, sums = updater.pick_assets(rel)
    assert inst["name"].endswith("arm64.dmg") and sums["name"] == "SHA256SUMS.txt"


def test_check_finds_newer_release(monkeypatch):
    monkeypatch.setattr(updater, "UPDATE_REPO", "someone/kirinuki-releases")
    monkeypatch.setattr(updater, "asset_suffix", lambda: "-Windows-x64-Setup.exe")
    release = {"tag_name": "v9.0.0", "body": "- new", "html_url": "https://example.invalid/r", "published_at": "2026-12-20",
               "assets": [{"name": "Kirinuki-9.0.0-Windows-x64-Setup.exe", "browser_download_url": "https://x/s.exe", "size": 5},
                          {"name": "SHA256SUMS.txt", "browser_download_url": "https://x/sums", "size": 1}]}
    monkeypatch.setattr(updater, "_get", lambda url, *a, **k: json.dumps(release).encode())
    upd = updater.check()
    assert upd["version"] == "9.0.0" and upd["installer"]["name"].endswith("Setup.exe")
    assert updater.check(skip="9.0.0")["skipped"] is True
    release["tag_name"] = "v0.0.1"
    assert updater.check() is None


# ------------------------------------------------------------------ YouTube
def test_youtube_connect_url_uses_pkce(monkeypatch, tmp_path):
    f = tmp_path / "client.json"
    f.write_text(json.dumps({"installed": {"client_id": "abc.apps.googleusercontent.com", "client_secret": "s"}}))
    monkeypatch.setenv("KIRINUKI_YOUTUBE_CLIENT", str(f))
    assert youtube.configured()
    url = youtube.connect_url("http://127.0.0.1:5000")
    q = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
    assert q["redirect_uri"] == ["http://127.0.0.1:5000/"]
    assert q["code_challenge_method"] == ["S256"] and q["state"][0] in youtube._pending
    ok, msg = youtube.finish_connect({"state": ["not-a-real-state"], "code": ["x"]})
    assert not ok and "expired" in msg
    ok, msg = youtube.finish_connect({"state": q["state"], "error": ["access_denied"]})
    assert not ok and "cancelled" in msg


def test_youtube_metadata_adds_shorts_tag():
    m = youtube.metadata("My goal", "", ["rl", ""], "public")
    assert "#Shorts" in m["snippet"]["description"] and m["status"]["privacyStatus"] == "public"
    assert youtube.metadata("x", "", [], "bogus")["status"]["privacyStatus"] == "private"


def test_youtube_expired_sign_in_is_forgotten(monkeypatch, tmp_path):
    import io
    import urllib.error
    f = tmp_path / "client.json"
    f.write_text(json.dumps({"installed": {"client_id": "abc", "client_secret": "s"}}))
    monkeypatch.setenv("KIRINUKI_YOUTUBE_CLIENT", str(f))
    youtube._save({"refresh_token": "old", "channel": "My Channel"})
    youtube._token.update(access=None, expires=0)

    def refused(url, fields):
        raise urllib.error.HTTPError(url, 400, "Bad Request", {}, io.BytesIO(b'{"error": "invalid_grant"}'))

    monkeypatch.setattr(youtube, "_post", refused)
    st = youtube.verify()
    assert not st["connected"] and st["expired"] and st["channel"] == "My Channel"
    with pytest.raises(ValueError, match="Connect your channel again"):
        youtube.access_token()


def test_youtube_offline_keeps_sign_in(monkeypatch, tmp_path):
    f = tmp_path / "client.json"
    f.write_text(json.dumps({"installed": {"client_id": "abc", "client_secret": "s"}}))
    monkeypatch.setenv("KIRINUKI_YOUTUBE_CLIENT", str(f))
    youtube._save({"refresh_token": "ok"})
    youtube._token.update(access=None, expires=0)

    def offline(url, fields):
        raise OSError("no network")

    monkeypatch.setattr(youtube, "_post", offline)
    st = youtube.verify()
    assert st["connected"] and not st["expired"]


def test_caption_phrases_never_overlap():
    words = [{"t0": 8.0, "t1": 8.38, "text": "Oh,"}, {"t0": 8.38, "t1": 8.85, "text": "what"},
             {"t0": 8.85, "t1": 9.08, "text": "a"}, {"t0": 9.08, "t1": 9.54, "text": "boy,"},
             {"t0": 9.54, "t1": 9.9, "text": "huh?"}]
    ass = engine.ass_script({"captions": True}, engine.FULL, 12.0, (), words)
    spans = []
    for line in ass.splitlines():
        if line.startswith("Dialogue:") and ",Cap," in line:
            f = line.split(",")
            to_s = lambda x: sum(float(v) * m for v, m in zip(x.split(":"), (3600, 60, 1)))  # noqa: E731
            spans.append((to_s(f[1]), to_s(f[2])))
    spans.sort()
    assert spans and all(a[1] <= b[0] + 1e-6 for a, b in zip(spans, spans[1:])), spans
