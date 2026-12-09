"""Original soundtrack for the Kirinuki trailer, synthesised with numpy/scipy.

    python trailer/music.py out.wav

120 BPM, 76 s, in F minor (Fm - Db - Ab - Eb, one chord per bar).  The arrangement
follows the edit in trailer/scenes.js:
    0-8 s   intro: pad + filtered pluck, soft kick from 4 s
    8-14 s  groove starts (kick, bass, pluck)
    14-26 s features: full groove with hats and claps
    26-30 s build: snare roll, riser, filter opening
    30-40 s DROP: supersaw chords, lead, everything pumping
    40-52 s groove, a little lighter (text, looks)
    52-58 s lift: the lead hook comes back, open hats (preview + platforms)
    58-70 s groove (enhance, themes)
    70-76 s final hit and pad tail
"""
import sys

import numpy as np
from scipy import signal

SR = 48000
BPM = 120
BEAT = 60 / BPM
BAR = 4 * BEAT
LENGTH = 76.0
END = 70.0                      # the final hit
LIFT = (52.0, 58.0)             # the lead hook returns, quieter than the drop
N = int(LENGTH * SR)
rng = np.random.default_rng(7)

PROG = [(53, 56, 60), (49, 53, 56), (56, 60, 63), (51, 55, 58)]   # Fm Db Ab Eb (midi)
ROOTS = [41, 37, 44, 39]                                          # bass roots


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


def chord_at(t):
    return int(t // BAR) % 4


def buf(stereo=True):
    return np.zeros((N, 2) if stereo else N)


def place(dst, src, t, gain=1.0, pan=0.0):
    i = int(round(t * SR))
    if i >= N:
        return
    src = src[: N - i]
    if dst.ndim == 2:
        l, r = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
        sl, sr = (src[:, 0], src[:, 1]) if src.ndim == 2 else (src, src)
        dst[i:i + len(src), 0] += sl * gain * l * 1.414
        dst[i:i + len(src), 1] += sr * gain * r * 1.414
    else:
        dst[i:i + len(src)] += src * gain


def saw(f, dur, phase=0.0):
    t = np.arange(int(dur * SR)) / SR
    return 2 * ((f * t + phase) % 1.0) - 1


def lp(x, fc, order=2):
    sos = signal.butter(order, min(fc, SR * 0.45), "low", fs=SR, output="sos")
    return signal.sosfilt(sos, x, axis=0)


def hp(x, fc, order=2):
    sos = signal.butter(order, fc, "high", fs=SR, output="sos")
    return signal.sosfilt(sos, x, axis=0)


def sweep_lp(x, cutoff_fn, block=256):
    """Low-pass with a cutoff that changes over time (cutoff_fn(t) -> Hz)."""
    y = np.zeros_like(x)
    zi = None
    for s in range(0, len(x), block):
        fc = cutoff_fn(s / SR)
        sos = signal.butter(2, min(max(fc, 40), SR * 0.45), "low", fs=SR, output="sos")
        if zi is None:
            zi = np.zeros((sos.shape[0], 2) + x.shape[1:])
        y[s:s + block], zi = signal.sosfilt(sos, x[s:s + block], axis=0, zi=zi)
    return y


def env(n, a=0.005, d=0.2, sustain=0.0, release=0.05):
    t = np.arange(n) / SR
    e = np.minimum(1, t / max(a, 1e-4)) * (sustain + (1 - sustain) * np.exp(-np.maximum(0, t - a) / d))
    r = int(release * SR)
    if r and n > r:
        e[-r:] *= np.linspace(1, 0, r)
    return e


# ------------------------------------------------------------------ instruments
def kick(level=1.0):
    n = int(0.45 * SR)
    t = np.arange(n) / SR
    f = 46 + 110 * np.exp(-t / 0.035)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.28)
    click = rng.standard_normal(n) * np.exp(-t / 0.004) * 0.35
    return np.tanh((body + hp(click, 2000)) * 1.6) * level


def clap():
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    e = sum(np.exp(-np.maximum(0, t - d) / 0.012) * (t >= d) for d in (0, 0.011, 0.022))
    e += 0.5 * np.exp(-np.maximum(0, t - 0.03) / 0.09) * (t >= 0.03)
    sos = signal.butter(2, [900, 5000], "band", fs=SR, output="sos")
    return signal.sosfilt(sos, noise * e) * 1.6


def hat(open_=False):
    n = int((0.25 if open_ else 0.06) * SR)
    t = np.arange(n) / SR
    x = hp(rng.standard_normal(n), 7000, 4) * np.exp(-t / (0.08 if open_ else 0.015))
    return x * (0.5 if open_ else 0.6)


def snare():
    n = int(0.2 * SR)
    t = np.arange(n) / SR
    tone = np.sin(2 * np.pi * 190 * t) * np.exp(-t / 0.05)
    noise = hp(rng.standard_normal(n), 1500) * np.exp(-t / 0.07)
    return (tone * 0.5 + noise) * 0.8


def supersaw(m, dur, voices=7, detune=0.18):
    out = 0
    for v in range(voices):
        cents = (v - (voices - 1) / 2) / ((voices - 1) / 2) * detune * 100
        out = out + saw(hz(m) * 2 ** (cents / 1200), dur, rng.random())
    return out / voices


def stereo_supersaw(m, dur):
    return np.stack([supersaw(m, dur), supersaw(m, dur)], axis=1)


def pluck(m, dur=0.22):
    n = int(dur * SR)
    x = (saw(hz(m), dur) + 0.5 * saw(hz(m) * 1.005, dur)) * env(n, 0.002, 0.08)
    return lp(x, 3200)


def bass_note(m, dur):
    n = int(dur * SR)
    x = 0.7 * saw(hz(m), dur) + 0.5 * np.sin(2 * np.pi * hz(m - 12) * np.arange(n) / SR)
    return lp(x, 700) * env(n, 0.004, 0.25, sustain=0.6, release=0.03)


# ------------------------------------------------------------------ arrangement
def sidechain_curve(kick_times, depth=0.65, release=0.16):
    g = np.ones(N)
    t = np.arange(N) / SR
    for k in kick_times:
        i = int(k * SR)
        j = min(N, i + int(0.5 * SR))
        g[i:j] = np.minimum(g[i:j], 1 - depth * np.exp(-(t[i:j] - k) / release))
    return g


def build():
    drums, bass, music, fx = buf(), buf(), buf(), buf()
    beats = np.arange(0, LENGTH, BEAT)

    # kick pattern
    kicks = [b for b in beats if (4 <= b < 8 and int(round(b / BEAT)) % 2 == 0)
             or (8 <= b < 26) or (26 <= b < 29.5) or (30 <= b < END)]
    kicks += [END]
    for b in kicks:
        lvl = 0.55 if b < 8 else 1.0
        place(drums, kick(lvl), b, 0.95)

    # claps on 2 and 4 from 14 s, snare roll 26-30
    for b in beats:
        bi = int(round(b / BEAT))
        if (14 <= b < 26 or 30 <= b < END) and bi % 4 in (1, 3):
            place(drums, clap(), b, 0.55)
    roll_t = 26.0
    while roll_t < 30.0:
        prog = (roll_t - 26) / 4
        place(drums, snare(), roll_t, 0.2 + 0.5 * prog, pan=0.1)
        roll_t += BEAT / (2 if prog < 0.5 else 4 if prog < 0.75 else 8)

    # hats: 8ths with open hats on the off-beat
    for k in range(int(LENGTH / (BEAT / 2))):
        t = k * BEAT / 2
        if 14 <= t < 26 or 30 <= t < END:
            off = k % 2 == 1
            place(drums, hat(open_=off and (30 <= t < 40 or LIFT[0] <= t < LIFT[1])), t, 0.32 if off else 0.22,
                  pan=0.25 if off else -0.2)
        elif 8 <= t < 14 and k % 2 == 1:
            place(drums, hat(), t, 0.16, pan=0.2)

    # bass: off-beat 8ths in the groove, rolling 16ths in the drop
    for k in range(int(LENGTH / (BEAT / 4))):
        t = k * BEAT / 4
        root = ROOTS[chord_at(t)]
        if 30 <= t < 40:
            if k % 4 != 0:
                place(bass, np.repeat(bass_note(root, BEAT / 4 * 0.9)[:, None], 2, 1), t, 0.55)
        elif (8 <= t < 26 or 40 <= t < END) and k % 4 == 2:
            place(bass, np.repeat(bass_note(root, BEAT / 2 * 0.9)[:, None], 2, 1), t, 0.6)

    # pad: whole song, slow attack, darker in the intro
    pad = buf()
    for bar in range(int(LENGTH / BAR)):
        t0 = bar * BAR
        if t0 >= LENGTH:
            break
        dur = BAR + 0.4 if t0 < END else LENGTH - END
        n = int(dur * SR)
        e = env(n, 0.5, 10, sustain=1.0, release=0.6 if t0 < END else 4.0)
        for m in PROG[chord_at(t0)]:
            place(pad, stereo_supersaw(m - 12, dur) * e[:, None], t0, 0.16)
    pad = sweep_lp(pad, lambda t: 500 + 2500 * min(1, max(0, (t - 4) / 22)) + (3000 if 30 <= t < 40 else 0))
    music += pad

    # pluck arpeggio (16ths), filtered open over the first half
    arp = buf()
    pattern = [0, 1, 2, 1, 2, 0, 1, 2]
    for k in range(int(LENGTH / (BEAT / 2))):
        t = k * BEAT / 2
        if t >= END or 30 <= t < 40:
            continue
        ch = PROG[chord_at(t)]
        m = ch[pattern[k % 8]] + 12
        place(arp, np.repeat(pluck(m)[:, None], 2, 1), t, 0.16, pan=0.35 * (1 if k % 2 else -1))
    arp = sweep_lp(arp, lambda t: 600 + 5000 * min(1, t / 28))
    music += arp

    # drop: big supersaw chords on the off-beats + a lead hook
    stabs = buf()
    for k in range(int(10 / (BEAT / 2))):
        t = 30 + k * BEAT / 2
        dur = BEAT / 2 * 0.95
        n = int(dur * SR)
        for m in PROG[chord_at(t)]:
            place(stabs, stereo_supersaw(m, dur) * env(n, 0.003, 0.2, 0.4, 0.02)[:, None], t, 0.22)
    music += lp(stabs, 7000)
    lead = buf()
    hook = [(0, 72, 0.75), (0.75, 75, 0.25), (1.0, 77, 0.5), (1.5, 75, 0.5), (2.0, 72, 1.0), (3.0, 70, 1.0)]
    for rep in range(int(10 / (2 * BAR)) + 1):
        for beat, m, length in hook:
            t = 30 + rep * 2 * BAR + beat * BEAT * 2
            if t >= 40:
                continue
            dur = length * BEAT * 2
            n = int(dur * SR)
            place(lead, stereo_supersaw(m, dur) * env(n, 0.01, 0.6, 0.7, 0.05)[:, None], t, 0.14)
    for rep in range(int((LIFT[1] - LIFT[0]) / (2 * BAR)) + 1):
        for beat, m, length in hook:
            t = LIFT[0] + rep * 2 * BAR + beat * BEAT * 2
            if t >= LIFT[1]:
                continue
            dur = length * BEAT * 2
            n = int(dur * SR)
            place(lead, stereo_supersaw(m, dur) * env(n, 0.01, 0.6, 0.7, 0.05)[:, None], t, 0.075)
    music += lp(lead, 6000)

    # FX: riser 26-30, reverse swell into 30, impacts at 30, LIFT and END, downlifters at 40 and the end of LIFT
    n = int(4 * SR)
    t = np.arange(n) / SR
    noise = rng.standard_normal(n)
    riser = sweep_lp(np.stack([noise, rng.standard_normal(n)], 1), lambda tt: 300 + 9000 * (tt / 4) ** 2)
    riser *= ((t / 4) ** 2)[:, None]
    tone = np.sin(2 * np.pi * np.cumsum(200 + 900 * (t / 4) ** 2) / SR) * (t / 4) ** 2
    place(fx, riser * 0.35 + np.repeat(tone[:, None], 2, 1) * 0.08, 26.0)
    small = int(2 * SR)                       # a short riser into the lift
    st = np.arange(small) / SR
    rise2 = sweep_lp(np.stack([rng.standard_normal(small), rng.standard_normal(small)], 1),
                     lambda tt: 400 + 6000 * (tt / 2) ** 2) * ((st / 2) ** 2)[:, None]
    place(fx, rise2 * 0.22, LIFT[0] - 2.0)
    for at, size in ((30.0, 1.0), (LIFT[0], 0.45), (END, 1.2)):
        m = int(3 * SR)
        tt = np.arange(m) / SR
        boom = np.sin(2 * np.pi * np.cumsum(38 + 60 * np.exp(-tt / 0.08)) / SR) * np.exp(-tt / 0.9)
        crash = hp(rng.standard_normal(m), 3000) * np.exp(-tt / 1.1) * 0.35
        place(fx, np.stack([boom + crash, boom + hp(rng.standard_normal(m), 3000) * np.exp(-tt / 1.1) * 0.35], 1), at, 0.9 * size)
    m = int(2 * SR)
    tt = np.arange(m) / SR
    down = sweep_lp(np.stack([rng.standard_normal(m)] * 2, 1), lambda x: 8000 * np.exp(-x * 2.5)) * np.exp(-tt / 0.8)[:, None]
    place(fx, down * 0.25, 40.0)
    place(fx, down * 0.15, LIFT[1])
    sw = int(1.0 * SR)
    swell = hp(rng.standard_normal(sw), 2000) * np.linspace(0, 1, sw) ** 3
    place(fx, np.stack([swell, swell[::-1][::-1]], 1), 29.0, 0.25)

    # sidechain: pump everything melodic against the kick
    sc = sidechain_curve([k for k in kicks if k >= 8])[:, None]
    music *= sc
    bass *= sidechain_curve([k for k in kicks if k >= 8], depth=0.8, release=0.1)[:, None]

    # space: a simple convolution reverb on the music bus
    ir_n = int(2.2 * SR)
    ir_t = np.arange(ir_n) / SR
    ir = np.stack([rng.standard_normal(ir_n), rng.standard_normal(ir_n)], 1) * np.exp(-ir_t / 0.55)[:, None]
    ir = lp(ir, 6000) * 0.012
    wet = np.stack([signal.fftconvolve(music[:, c], ir[:, c])[:N] for c in range(2)], 1)

    # section levels, so the drop is clearly the biggest moment
    pts = [(0, 0.55), (8, 0.5), (13.9, 0.5), (14, 0.62), (26, 0.62), (29.95, 0.8), (30, 1.0), (39.9, 1.0),
           (40, 0.72), (LIFT[0] - 0.1, 0.75), (LIFT[0], 0.86), (LIFT[1] - 0.1, 0.86), (LIFT[1], 0.72),
           (END - 0.1, 0.76), (END, 1.0), (LENGTH, 1.0)]
    tt = np.arange(N) / SR
    auto = np.interp(tt, [p[0] for p in pts], [p[1] for p in pts])[:, None]
    mix = (drums * 0.8 + bass * 0.9 + music + wet * 0.6) * auto + fx * 0.8
    fade = np.ones(N)
    fade[-int(1.5 * SR):] = np.linspace(1, 0, int(1.5 * SR)) ** 2
    mix *= fade[:, None]
    mix = np.tanh(mix * 1.15) / np.tanh(1.15)
    mix /= np.max(np.abs(mix)) / 0.93
    return mix


def main(out):
    import wave
    mix = build()
    pcm = (np.clip(mix, -1, 1) * 32767).astype("<i2")
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())
    print(out, f"{LENGTH:.0f}s")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "music.wav")
