"""Voice-over and final audio mix for the trailer, voiced locally with Kokoro TTS.

    .venv-tts/bin/python trailer/voice.py              # make any missing lines, then mix
    .venv-tts/bin/python trailer/voice.py 02_short     # redo just these lines, then mix
    .venv-tts/bin/python trailer/voice.py --all        # redo every line

Needs a Python 3.10-3.12 venv with kokoro-onnx, soundfile, numpy and scipy, and the two
model files (kokoro-v1.0.onnx, voices-v1.0.bin) in trailer/kokoro/.

The words live in trailer/script.json as [name, text] pairs.  Words Kokoro mispronounces
(the product name) are given as phonemes in SAY_AS; a line is redone when its phonemes change.
Each line becomes output/trailer/vo/<name>.wav (raw 24 kHz Kokoro output), is cleaned up
(48 kHz, 85 Hz high-pass, equal speech loudness, tanh soft limit), placed at its cue from
CUES, and mixed over the soundtrack with the music ducked ~70 % under the voice.  The master
is levelled with two-pass loudnorm to -14 LUFS / -1.5 dBTP.  Output: output/trailer/mix.wav
"""
import json
import os
import re
import subprocess
import sys

import numpy as np
import soundfile as sf
from scipy.signal import butter, resample_poly, sosfilt

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HERE = os.path.join(ROOT, "trailer")
OUT = os.path.join(ROOT, "output", "trailer")
VO_DIR = os.path.join(OUT, "vo")
FFMPEG = "/opt/homebrew/bin/ffmpeg"
SR = 48000
LENGTH = 76.0

VOICE, SPEED, LANG = "af_heart", 0.95, "en-us"
MAX_SPEED = 1.10            # how far a line may be sped up to fit its window
VOICE_RMS_DB = -17.0        # speech loudness of every line before the master
MUSIC_GAIN = 0.8
DUCK = 0.70                 # music drops by this much while the voice speaks
MIN_GAP = 0.3               # space a line must leave before the next one starts

# words Kokoro gets wrong, as the phonemes to say instead (script.json keeps the real spelling)
SAY_AS = {
    "Kirinuki": "kˌiːɹiːnˈuːkiː",  # kee-ree-nuu-kee
}

# name: (start s, latest end s) -- cues follow trailer/scenes.js
CUES = {
    "01_raw": (0.9, 6.6),
    "02_short": (8.4, 13.7),
    "03_drop_in": (14.4, 17.9),
    "04_goals": (18.4, 21.6),
    "05_drop": (22.3, 25.9),
    "06_cut": (26.3, 29.7),
    "07_text": (40.5, 45.8),
    "08_looks": (46.4, 51.6),
    "09_preview": (52.4, 57.8),
    "10_enhance": (58.5, 63.8),
    "11_free": (64.3, 69.7),
    "12_outro": (70.9, 75.0),
}

_kokoro = None


def kokoro():
    global _kokoro
    if _kokoro is None:
        from kokoro_onnx import Kokoro
        d = os.path.join(HERE, "kokoro")
        _kokoro = Kokoro(os.path.join(d, "kokoro-v1.0.onnx"), os.path.join(d, "voices-v1.0.bin"))
    return _kokoro


def to_phonemes(text):
    """Phonemize a line, putting the hand-tuned phonemes in for words in SAY_AS."""
    from kokoro_onnx.tokenizer import Tokenizer
    tok = Tokenizer()
    parts = re.split("(" + "|".join(map(re.escape, SAY_AS)) + ")", text)
    out = []
    for p in parts:
        if p in SAY_AS:
            out.append(SAY_AS[p])
        elif p.strip():
            ph = tok.phonemize(p, LANG)
            out.append((" " if p[0] == " " else "") + ph.strip() + (" " if p[-1] == " " else ""))
        else:
            out.append(p)
    return "".join(out)


def generate(name, text, speed):
    samples, sr = kokoro().create(to_phonemes(text), voice=VOICE, speed=speed, lang=LANG, is_phonemes=True)
    path = os.path.join(VO_DIR, f"{name}.wav")
    sf.write(path, samples, sr)
    with open(path + ".json", "w") as f:
        json.dump({"text": text, "phonemes": to_phonemes(text), "voice": VOICE, "speed": speed}, f)
    return path


def trim(x, sr, floor_db=-45):
    """Cut leading and trailing silence, keeping 20 ms of air at each end."""
    level = np.abs(x)
    thr = level.max() * 10 ** (floor_db / 20)
    idx = np.nonzero(level > thr)[0]
    pad = int(0.02 * sr)
    return x[max(0, idx[0] - pad): idx[-1] + pad] if len(idx) else x


def clean(path):
    x, sr = sf.read(path, dtype="float32")
    if x.ndim > 1:
        x = x.mean(axis=1)
    x = trim(x, sr)
    x = resample_poly(x, SR, sr).astype(np.float32)
    x = sosfilt(butter(4, 85, "highpass", fs=SR, output="sos"), x).astype(np.float32)
    # loudness over the speech only: 20 ms windows within 35 dB of the loudest one
    win = int(0.02 * SR)
    n = len(x) // win
    rms = np.sqrt((x[: n * win].reshape(n, win) ** 2).mean(axis=1) + 1e-12)
    speech = rms[rms > rms.max() * 10 ** (-35 / 20)]
    level = np.sqrt((speech ** 2).mean())
    x *= 10 ** (VOICE_RMS_DB / 20) / level
    x = np.tanh(1.3 * x) / 1.3
    # 6 ms fades so the ends never click
    f = int(0.006 * SR)
    x[:f] *= np.linspace(0, 1, f)
    x[-f:] *= np.linspace(1, 0, f)
    return x


def pauses(x, min_len=0.12, floor_db=-40):
    """Silent gaps inside a line, as (start, end) seconds."""
    win = int(0.01 * SR)
    n = len(x) // win
    rms = np.sqrt((x[: n * win].reshape(n, win) ** 2).mean(axis=1) + 1e-12)
    quiet = rms < rms.max() * 10 ** (floor_db / 20)
    gaps, start = [], None
    for i, q in enumerate(quiet):
        if q and start is None:
            start = i
        elif not q and start is not None:
            if (i - start) * win / SR >= min_len and start > 0:
                gaps.append((round(start * win / SR, 2), round(i * win / SR, 2)))
            start = None
    return gaps


def follower(mask, attack=0.030, release=0.450, rate=1000):
    """Envelope follower over a 0/1 speaking mask, run at 1 kHz then stretched to SR."""
    step = SR // rate
    m = mask[: len(mask) // step * step].reshape(-1, step).max(axis=1).astype(np.float64)
    a, r = np.exp(-1 / (attack * rate)), np.exp(-1 / (release * rate))
    env = np.zeros_like(m)
    e = 0.0
    for i, v in enumerate(m):
        c = a if v > e else r
        e = c * e + (1 - c) * v
        env[i] = e
    env = np.repeat(env, step)
    return np.pad(env, (0, len(mask) - len(env)), mode="edge")


def loudnorm(src, dst):
    target = "I=-14:TP=-1.5:LRA=11"
    p = subprocess.run([FFMPEG, "-hide_banner", "-i", src, "-af", f"loudnorm={target}:print_format=json",
                        "-f", "null", "-"], capture_output=True, text=True)
    m = json.loads(re.findall(r"\{[^{}]*\}", p.stderr)[-1])
    af = (f"loudnorm={target}:linear=true:measured_I={m['input_i']}:measured_TP={m['input_tp']}"
          f":measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']},"
          f"aresample={SR}")
    subprocess.run([FFMPEG, "-v", "error", "-y", "-i", src, "-af", af, "-ar", str(SR),
                    "-c:a", "pcm_s16le", dst], check=True)
    return m


def main(args):
    os.makedirs(VO_DIR, exist_ok=True)
    script = json.load(open(os.path.join(HERE, "script.json")))
    redo = set(n for n, _ in script) if "--all" in args else set(args)
    lines = []
    for name, text in script:
        start, end = CUES[name]
        path = os.path.join(VO_DIR, f"{name}.wav")
        meta = path + ".json"
        old = json.load(open(meta)) if os.path.exists(meta) else {}
        speed = SPEED
        if name in redo or old.get("phonemes") != to_phonemes(text) or old.get("voice") != VOICE:
            generate(name, text, speed)
        else:
            speed = old.get("speed", SPEED)
        x = clean(path)
        while start + len(x) / SR > end and speed < MAX_SPEED - 1e-6:    # speed up a little to fit
            speed = round(speed + 0.05, 2)
            generate(name, text, speed)
            x = clean(path)
        lines.append((name, start, end, x, speed))

    track = np.zeros(int(LENGTH * SR), np.float32)
    ok = True
    for i, (name, start, end, x, speed) in enumerate(lines):
        stop = start + len(x) / SR
        nxt = lines[i + 1][1] if i + 1 < len(lines) else LENGTH
        room = nxt - stop
        flag = ""
        if stop > end:
            flag, ok = " OVER window", False
        if room < MIN_GAP:
            flag, ok = f" only {room:.2f}s before next", False
        print(f"  {name:11s} {start:5.2f}-{stop:5.2f}s  speed {speed:.2f}  gap {room:4.2f}s{flag}  pauses {pauses(x)}")
        a = int(start * SR)
        track[a:a + len(x)] += x[: len(track) - a]

    vo = os.path.join(OUT, "vo.wav")
    sf.write(vo, track, SR, subtype="FLOAT")

    music, sr = sf.read(os.path.join(OUT, "Kirinuki Theme.wav"), dtype="float32")
    assert sr == SR
    music = music[: len(track)] * MUSIC_GAIN
    speaking = np.abs(track) > 10 ** (-40 / 20)
    gain = 1 - DUCK * follower(speaking)
    mix = music * gain[:, None] + track[:, None]
    pre = os.path.join(OUT, "mix-pre.wav")
    sf.write(pre, mix, SR, subtype="FLOAT")
    m = loudnorm(pre, os.path.join(OUT, "mix.wav"))
    os.remove(pre)
    print(f"  pre-master {m['input_i']} LUFS, {m['input_tp']} dBTP -> mix.wav")
    if not ok:
        print("WARNING: some lines don't fit their cue windows")


if __name__ == "__main__":
    main(sys.argv[1:])
