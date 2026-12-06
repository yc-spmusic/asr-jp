"""Energy-gate segmentation.

Silero VAD is trained to find *speech*; this material is largely breathy
whispers, moans and non-verbal vocalisation - audible, but not 'speech' to
Silero, which is why VAD recall on the full files was only ~54%. This gates on
audibility relative to the file's own noise floor instead.
"""
import numpy as np

FRAME = 0.02  # 20 ms


def segment(audio, sr=16000, gate_db=6.0, close_gap_s=0.30,
            min_len_s=0.20, max_len_s=12.0, pad_s=0.20):
    hop = int(sr * FRAME)
    n = len(audio) // hop
    if n == 0:
        return []
    rms = np.sqrt(np.maximum(
        np.mean(audio[:n*hop].reshape(n, hop).astype(np.float64) ** 2, axis=1), 1e-24))
    db = 20 * np.log10(rms)

    floor = np.percentile(db, 20)
    active = db > (floor + gate_db)

    # close short gaps
    gap = int(round(close_gap_s / FRAME))
    idx = np.flatnonzero(active)
    if idx.size == 0:
        return []
    filled = active.copy()
    for a, b in zip(idx, idx[1:]):
        if 1 < b - a <= gap:
            filled[a:b] = True

    # contiguous runs -> regions
    edges = np.diff(filled.astype(np.int8))
    starts = list(np.flatnonzero(edges == 1) + 1)
    ends = list(np.flatnonzero(edges == -1) + 1)
    if filled[0]:
        starts.insert(0, 0)
    if filled[-1]:
        ends.append(n)

    regions = []
    for s, e in zip(starts, ends):
        t0, t1 = s * FRAME, e * FRAME
        if t1 - t0 < min_len_s:
            continue
        # split anything over max_len at its quietest interior frame
        stack = [(s, e)]
        while stack:
            a, b = stack.pop()
            if (b - a) * FRAME <= max_len_s:
                regions.append((a, b))
                continue
            lo = a + int(0.3 * (b - a))
            hi = a + int(0.7 * (b - a))
            cut = lo + int(np.argmin(db[lo:hi])) if hi > lo else (a + b) // 2
            stack.extend([(a, cut), (cut, b)])

    regions.sort()
    total = len(audio) / sr
    out = []
    for a, b in regions:
        s0 = max(0.0, a * FRAME - pad_s)
        s1 = min(total, b * FRAME + pad_s)
        if out and s0 <= out[-1][1]:
            # Padding made these overlap. Merging is only safe while the result
            # stays inside max_len_s - otherwise the merge silently undoes the
            # split above and rebuilds the oversized region we just broke up.
            if s1 - out[-1][0] <= max_len_s:
                out[-1] = (out[-1][0], max(out[-1][1], s1))
            else:
                s0 = out[-1][1]               # abut instead of merging
                if s1 > s0:
                    out.append((s0, s1))
        else:
            out.append((s0, s1))
    return [{"start": int(s * sr), "end": int(e * sr)} for s, e in out]
