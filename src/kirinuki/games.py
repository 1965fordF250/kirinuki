"""Game packs and finding the big moments in a clip.

A game pack says what the big moment is called, how to find it, which goal-text ideas to
offer and which look suits the game. Finding moments uses the sound (always), the kill feed
(optional, for shooters: watches a corner of the screen for new rows) and the voice chat
(optional, when the speech model is installed: "let's go", "no way"...).
"""
import re

import numpy as np

from . import engine, system

GAMES = {
    "rocket-league": {"label": "Rocket League", "word": "goal", "detect": "explosion", "multi": False,
                      "look": "rocket-league", "feed": None, "pre": 7.0, "post": 3.5,
                      "labels": ["GOAL!", "1v3 CLUTCH", "WHAT A SAVE", "CALCULATED", "OVERTIME", "NO WAY",
                                 "FLIP RESET", "CEILING SHOT"]},
    "cs2": {"label": "Counter-Strike 2", "word": "play", "detect": "burst", "multi": True, "look": "tactical",
            "feed": [0.70, 0.07, 0.29, 0.22], "pre": 6.0, "post": 3.0,
            "labels": ["ACE", "1v5 CLUTCH", "1v3 CLUTCH", "4K", "ONE TAP", "NO SCOPE", "WALLBANG", "NINJA DEFUSE"]},
    "valorant": {"label": "Valorant", "word": "play", "detect": "burst", "multi": True, "look": "valorant",
                 "feed": [0.70, 0.08, 0.29, 0.22], "pre": 6.0, "post": 3.0,
                 "labels": ["ACE", "1v4 CLUTCH", "ONE TAP", "OP SHOT", "FLAWLESS", "THRIFTY", "TEAM ACE", "NO WAY"]},
    "cod": {"label": "Call of Duty", "word": "play", "detect": "burst", "multi": True, "look": "gritty",
            "feed": None, "pre": 6.0, "post": 3.0,
            "labels": ["NUKE", "QUAD FEED", "TEAM WIPE", "COLLATERAL", "TRICKSHOT", "QUICKSCOPE", "1v4 CLUTCH"]},
    "apex": {"label": "Apex Legends", "word": "play", "detect": "burst", "multi": True, "look": "gritty",
             "feed": [0.68, 0.06, 0.31, 0.2], "pre": 7.0, "post": 3.5,
             "labels": ["SQUAD WIPE", "20 BOMB", "1v3 CLUTCH", "CHAMPION", "THIRD PARTY", "NO WAY"]},
    "deadlock": {"label": "Deadlock", "word": "play", "detect": "burst", "multi": True, "look": "cinematic",
                 "feed": None, "pre": 7.0, "post": 3.5,
                 "labels": ["TEAM WIPE", "SOLO KILL", "OUTPLAYED", "1v3", "SHUTDOWN", "STOLEN", "NO WAY"]},
    "fortnite": {"label": "Fortnite", "word": "play", "detect": "burst", "multi": True, "look": "fortnite",
                 "feed": None, "pre": 6.0, "post": 3.5,
                 "labels": ["VICTORY ROYALE", "BOX FIGHT", "ONE PUMP", "TRIPLE ELIM", "CLUTCH", "NO SCOPE"]},
    "other": {"label": "Another game", "word": "play", "detect": "burst", "multi": True, "look": "clean",
              "feed": None, "pre": 6.0, "post": 3.5,
              "labels": ["CLUTCH", "NO WAY", "WHAT A PLAY", "INSANE", "LET'S GO", "OUTPLAYED"]},
}
DEFAULT = "rocket-league"
MAX_MOMENTS = 5                 # per clip; more than this is noise, not highlights
LONG_CLIP = 120.0               # longer than this: a recording to find highlights in, not a clip

HYPE = re.compile(r"\b(let'?s go+|no way|oh my god|holy|what|yes+|clutch|ace|insane|lets go+|nice|wow|"
                  r"get rekt|easy|sheesh|oh my)\b", re.I)


def game(gid):
    return GAMES.get(gid) or GAMES[DEFAULT]


def public():
    """The packs as the UI needs them."""
    return {k: {kk: v[kk] for kk in ("label", "word", "look", "labels", "feed", "multi")} for k, v in GAMES.items()}


# ------------------------------------------------------------------ sound
def _peaks(score, min_gap, floor, rel, limit):
    """Indexes of local maxima of score that are >= floor and >= rel * the best, best first."""
    order = np.argsort(score)[::-1]
    best = score[order[0]] if len(order) else 0
    picked = []
    for i in order:
        if score[i] < max(floor, rel * best) or len(picked) >= limit:
            break
        if all(abs(i - j) >= min_gap for j in picked):
            picked.append(int(i))
    return picked


def sound_moments(env, win=0.05, kind="burst", limit=MAX_MOMENTS):
    """[(seconds, score)] of the big moments in a loudness envelope (dB per `win` seconds).

    explosion: a jump that stays loud (a goal explosion and the cheer after it).
    burst: a sudden jump above the clip's usual level (gunfire, an ability, the shout after a kill);
    several can be found, at least 1.5 s apart."""
    n = len(env)
    if n < 30:
        return []
    c = np.concatenate([[0.0], np.cumsum(env)])

    def mean(a, b):
        a, b = np.clip(a, 0, n), np.clip(b, 0, n)
        return (c[b] - c[a]) / np.maximum(1, b - a)

    i = np.arange(n)
    after = mean(i, i + 3)
    before = mean(i - 16, i)
    jump = after - before
    if kind == "explosion":
        sustain = mean(i, i + int(1.5 / win))
        score = jump + 0.4 * (sustain - np.median(env))
    else:
        score = jump + 0.3 * (mean(i, i + 20) - np.median(env))
    score[:12] = -99                     # nothing in the first 0.6 s
    score[n - 4:] = -99
    picked = _peaks(score, int(1.5 / win), 4.0, 0.55, limit)
    return sorted((round(max(0.0, j * win - engine.REACTION_LAG), 2), float(score[j])) for j in picked)


# ------------------------------------------------------------------ kill feed
def feed_moments(path, region, fps=10, start=0.0, length=None, limit=MAX_MOMENTS):
    """[(seconds, score)] when a new row appears in the kill feed (the screen area `region`,
    [x, y, w, h] as fractions of the frame). New rows add hard edges (text, icons) that stay
    for a few seconds, so this looks for a lasting step up in edge detail."""
    x, y, w, h = [float(v) for v in region]
    gw, gh = 160, 72
    cmd = [system.tool("ffmpeg"), "-v", "error"] + (["-ss", engine.num(start)] if start else []) + ["-i", path]
    if length:
        cmd += ["-t", engine.num(length)]
    cmd += ["-an", "-vf", f"fps={fps},crop=iw*{w:.4f}:ih*{h:.4f}:iw*{x:.4f}:ih*{y:.4f},scale={gw}:{gh},format=gray",
            "-f", "rawvideo", "-"]
    p = system.run(cmd, binary=True)
    raw = np.frombuffer(p.stdout or b"", dtype=np.uint8)
    k = len(raw) // (gw * gh)
    if k < 3 * fps:
        return []
    fr = raw[: k * gw * gh].reshape(k, gh, gw).astype(np.float32)
    edges = np.abs(np.diff(fr, axis=2)).mean(axis=(1, 2)) + np.abs(np.diff(fr, axis=1)).mean(axis=(1, 2))
    c = np.concatenate([[0.0], np.cumsum(edges)])

    def mean(a, b):
        a, b = np.clip(a, 0, k), np.clip(b, 0, k)
        return (c[b] - c[a]) / np.maximum(1, b - a)

    i = np.arange(k)
    step = mean(i + 2, i + 2 + fps) - mean(i - fps, i - 1)
    noise = np.median(np.abs(np.diff(edges))) * 1.4826 + 1e-3
    score = step / noise
    score[: fps] = -99
    picked = _peaks(score, fps, 6.0, 0.35, limit)
    return sorted((round(start + j / fps, 2), float(score[j])) for j in picked)


# ------------------------------------------------------------------ voice chat
def voice_moments(words, lag=1.0):
    """[(seconds, score)] just before hype words in the voice chat ("let's go", "no way"...)."""
    out = []
    for wd in words:
        if HYPE.search(wd.get("text", "")):
            t = max(0.0, wd["t0"] - lag)
            if not out or t - out[-1][0] > 1.5:
                out.append((round(t, 2), 6.0))
    return out


# ------------------------------------------------------------------ together
def find_moments(path, duration, gid=DEFAULT, feed=None, words=None, env=None, limit=MAX_MOMENTS):
    """The clip's big moments: {"main": seconds, "extra": [seconds], "confidence": 0..1, "how": [...]}.

    feed: a kill-feed region to watch (None: don't); words: voice-chat words to use (None: don't)."""
    g = game(gid)
    if g["detect"] == "explosion" and not feed and not words:
        t, conf = engine.detect_goal(path, duration)
        return {"main": float(t), "extra": [], "confidence": float(conf), "how": ["sound"]}
    if env is None:
        env = engine._audio_envelope(path)
    cands = sound_moments(env, kind=g["detect"], limit=limit)
    how = ["sound"]
    if feed:
        fm = feed_moments(path, feed, limit=limit)
        if fm:
            how.append("kill feed")
            cands = _merge(cands, [(t, s + 8.0) for t, s in fm])
    if words:
        vm = voice_moments(words)
        if vm:
            how.append("voice")
            cands = _merge(cands, vm)
    if not cands:
        return {"main": round(duration * 0.5, 2), "extra": [], "confidence": 0.0, "how": how}
    best = max(cands, key=lambda x: x[1])
    keep = [best] if not g["multi"] else sorted(sorted(cands, key=lambda x: -x[1])[:limit])
    conf = max(0.0, min(1.0, (best[1] - 4) / 14))
    return {"main": best[0], "extra": [t for t, _ in keep if t != best[0]], "confidence": round(conf, 2), "how": how}


def _merge(a, b, near=1.2):
    """Join two candidate lists; candidates within `near` seconds become one (scores add up)."""
    out = [list(x) for x in sorted(a)]
    for t, s in b:
        hit = next((x for x in out if abs(x[0] - t) <= near), None)
        if hit:
            hit[1] += s
            if s > 6:                      # trust the kill feed's timing over the sound's
                hit[0] = t
        else:
            out.append([t, s])
    return sorted((round(t, 2), s) for t, s in out)


# ------------------------------------------------------------------ long recordings
def highlights(path, duration, gid=DEFAULT, feed=None, count=8, progress=None):
    """The best `count` moments of a long recording as clip windows:
    [{"start", "end", "goal", "extra", "score"}], in time order."""
    g = game(gid)
    if progress:
        progress("Listening to the recording…")
    env = engine._audio_envelope(path)
    kind = "explosion" if g["detect"] == "explosion" else "burst"
    cands = sound_moments(env, kind=kind, limit=count * 4)
    if feed:
        if progress:
            progress("Watching the kill feed…")
        cands = _merge(cands, [(t, s + 8.0) for t, s in feed_moments(path, feed, fps=5, limit=count * 6)])
    best = sorted(cands, key=lambda x: -x[1])
    windows = []
    for t, s in best:
        a, b = max(0.0, t - g["pre"]), min(duration, t + g["post"])
        clash = next((w for w in windows if a < w["end"] and b > w["start"]), None)
        if clash:                                   # same fight: another moment of that window
            if clash["start"] <= t <= clash["end"] and all(abs(t - m) >= 1.5 for m in [clash["goal"]] + clash["extra"]):
                clash["extra"].append(t)
            continue
        if len(windows) < count:
            windows.append({"start": round(a, 2), "end": round(b, 2), "goal": t, "extra": [], "score": round(s, 1)})
    return sorted(windows, key=lambda w: w["start"])
