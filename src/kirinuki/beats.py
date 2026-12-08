"""Song analysis with numpy only: beat times, tempo, the drop, and a waveform for the UI.

Beat tracking follows the classic approach (Ellis 2007, as used by librosa):
spectral-flux onset envelope -> tempo from its autocorrelation -> dynamic programming
that picks beats on strong onsets while keeping an even spacing.
"""
import numpy as np

from . import system

SR = 22050
HOP = 512
N_FFT = 2048


def load_audio(path, sr=SR):
    p = system.run([system.tool("ffmpeg"), "-v", "error", "-i", path, "-vn", "-ac", "1",
                    "-ar", str(sr), "-f", "f32le", "-"], binary=True)
    if p.returncode != 0:
        raise ValueError("Couldn't read that audio file: "
                         + p.stderr.decode("utf-8", "replace").strip()[-300:])
    y = np.frombuffer(p.stdout, dtype=np.float32)
    if len(y) < sr * 5:
        raise ValueError("That song is too short (under 5 seconds).")
    return y


def _band_matrix(n_bins, sr, n_bands=48, fmin=30.0):
    """Sum FFT bins into log-spaced bands (a cheap stand-in for a mel filterbank)."""
    freqs = np.linspace(0, sr / 2, n_bins)
    edges = np.geomspace(fmin, sr / 2, n_bands + 1)
    m = np.zeros((n_bins, n_bands), dtype=np.float32)
    for b in range(n_bands):
        sel = (freqs >= edges[b]) & (freqs < edges[b + 1])
        if not sel.any():                      # very narrow low band: take the nearest bin
            sel = np.zeros(n_bins, bool)
            sel[np.argmin(np.abs(freqs - edges[b]))] = True
        m[sel, b] = 1.0 / sel.sum()
    return m


def onset_envelope(y, sr=SR):
    n_frames = 1 + (len(y) - N_FFT) // HOP
    win = np.hanning(N_FFT).astype(np.float32)
    bands = _band_matrix(N_FFT // 2 + 1, sr)
    env = np.zeros(n_frames, dtype=np.float32)
    rms = np.zeros(n_frames, dtype=np.float32)
    prev = None
    step = 1024
    offsets = np.arange(N_FFT)
    for i0 in range(0, n_frames, step):
        i1 = min(n_frames, i0 + step)
        idx = offsets[None, :] + HOP * np.arange(i0, i1)[:, None]
        frames = y[idx]
        rms[i0:i1] = np.sqrt((frames ** 2).mean(axis=1))
        spec = np.abs(np.fft.rfft(frames * win, axis=1)).astype(np.float32)
        logb = np.log1p(1000.0 * (spec @ bands))
        stacked = logb if prev is None else np.vstack([prev[None, :], logb])
        flux = np.maximum(0.0, np.diff(stacked, axis=0)).sum(axis=1)
        if prev is None:
            flux = np.concatenate([[0.0], flux])
        env[i0:i1] = flux
        prev = logb[-1]
    # remove slow trends so quiet and loud sections both show their beats
    k = int(round(0.4 * sr / HOP))
    trend = np.convolve(env, np.ones(k) / k, mode="same")
    env = np.maximum(0.0, env - trend)
    sd = env.std()
    if sd > 0:
        env /= sd
    return env, rms


def estimate_period(env, fps, lo=70.0, hi=180.0, center=120.0):
    """Beat period in frames: autocorrelation peak, weighted towards ~120 BPM."""
    x = env - env.mean()
    n = len(x)
    f = np.fft.rfft(x, 2 * n)
    ac = np.fft.irfft(f * np.conj(f))[:n]
    lags = np.arange(int(fps * 60 / hi), int(fps * 60 / lo) + 1)
    bpm = 60.0 * fps / lags
    weight = np.exp(-0.5 * (np.log2(bpm / center) / 0.9) ** 2)
    score = ac[lags] * weight
    i = int(np.argmax(score))
    lag = float(lags[i])
    if 0 < i < len(lags) - 1:                       # parabolic refinement
        a, b, c = score[i - 1], score[i], score[i + 1]
        denom = a - 2 * b + c
        if denom != 0:
            lag += 0.5 * (a - c) / denom
    return lag


def track_beats(env, period, tightness=100.0):
    n = len(env)
    lo, hi = int(round(period / 2)), int(round(2 * period))
    offs = np.arange(-hi, -lo + 1)
    cost = -tightness * np.log(-offs / period) ** 2
    score = env.astype(np.float64).copy()
    back = -np.ones(n, dtype=np.int64)
    for i in range(n):
        prev = i + offs
        ok = prev >= 0
        if not ok.any():
            continue
        cand = score[prev[ok]] + cost[ok]
        j = int(np.argmax(cand))
        if cand[j] > 0:
            score[i] = env[i] + cand[j]
            back[i] = prev[ok][j]
    # start from the best-scoring frame in the last beat period, then follow the links back
    tail = max(0, n - int(round(period)))
    i = tail + int(np.argmax(score[tail:]))
    beats = []
    while i >= 0:
        beats.append(i)
        i = back[i]
    beats = np.array(beats[::-1])
    # drop beats in silent lead-in / tail
    smooth = np.convolve(env, np.ones(int(period)) / int(period), mode="same")
    strong = smooth[beats] > 0.1 * np.median(smooth[beats])
    if strong.any():
        first, last = np.argmax(strong), len(strong) - np.argmax(strong[::-1])
        beats = beats[first:last]
    return beats


def analyse(path):
    """Returns dict: duration, bpm, beats (seconds), drop (seconds), drop_index, waveform."""
    y = load_audio(path)
    env, rms = onset_envelope(y)
    fps = SR / HOP
    period = estimate_period(env, fps)
    frames = track_beats(env, period)
    beats = (frames * HOP + N_FFT // 2) / SR      # frame centre, not frame start
    duration = len(y) / SR
    db = 20 * np.log10(rms + 1e-9)
    t = np.arange(len(rms)) * HOP / SR

    def energy(a, b):
        m = (t >= a) & (t < b)
        return float(20 * np.log10(rms[m].mean() + 1e-9)) if m.any() else -99.0

    drop_i = None
    if len(beats) > 24:
        loud = [energy(beats[i], beats[i + 8]) for i in range(len(beats) - 8)]
        peak = max(loud)
        best = -1e9
        for i in range(8, len(beats) - 8):
            if not (0.1 * duration < beats[i] < 0.85 * duration):
                continue
            rise = loud[i] - energy(beats[i - 8], beats[i])
            score = rise + (loud[i] - peak)       # a big jump into one of the loudest parts
            if score > best:
                best, drop_i = score, i
    if drop_i is None:
        drop_i = min(len(beats) - 1, 8) if len(beats) else 0

    # waveform for the UI: 800 peaks scaled 0..1
    n_points = 800
    chunks = np.array_split(np.abs(y), n_points)
    wave = np.array([c.max() if len(c) else 0.0 for c in chunks])
    wave = wave / (wave.max() or 1.0)
    return {
        "duration": round(duration, 3),
        "bpm": round(60.0 * fps / period, 1),
        "beats": [round(float(b), 4) for b in beats],
        "drop_index": int(drop_i),
        "drop": round(float(beats[drop_i]), 3) if len(beats) else 0.0,
        "waveform": [round(float(v), 3) for v in wave],
        "loudness_db": round(float(np.median(db)), 1),
    }
