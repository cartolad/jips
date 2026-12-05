"""F0 + intensity contour of one clip, shared by training and checking."""

import os
import subprocess
import tempfile
import numpy as np
import parselmouth

K = 40


def load(path):
    try:
        return parselmouth.Sound(path)
    except Exception:
        with tempfile.TemporaryDirectory() as d:
            wav = os.path.join(d, "a.wav")
            subprocess.run(
                ["ffmpeg", "-v", "error", "-i", path, "-ac", "1", "-ar", "22050", wav],
                check=True,
            )
            return parselmouth.Sound(wav)


def contour(snd):
    """(f0 K points in semitones re clip median, NaN unvoiced; db K points re max; speech seconds)"""
    if snd.n_channels > 1:
        snd = snd.convert_to_mono()
    inten = snd.to_intensity(minimum_pitch=75, time_step=0.005)
    t_i = inten.xs()
    db = inten.values[0]
    speech = db > db.max() - 25
    if speech.sum() < 5:
        return None
    t0, t1 = t_i[np.argmax(speech)], t_i[len(speech) - 1 - np.argmax(speech[::-1])]
    p = snd.to_pitch_ac(time_step=0.005, pitch_floor=60, pitch_ceiling=500)
    f0 = p.selected_array["frequency"]
    t_p = p.xs()
    voiced = f0 > 0
    if voiced.sum() < 5:
        return None
    st = np.where(
        voiced, 12 * np.log2(np.where(voiced, f0, 1) / np.median(f0[voiced])), np.nan
    )
    grid = np.linspace(t0, t1, K)
    f0g = st[np.clip(np.searchsorted(t_p, grid), 0, len(st) - 1)]
    dbg = np.interp(grid, t_i, db) - db.max()
    return f0g.astype(np.float32), dbg.astype(np.float32), float(t1 - t0)


def features(f0, db, morae, dur):
    """Feature vector for one clip, 2-6 morae. The contour is also given
    normalised by the clip's own pitch range, so a narrow-range speaker's
    drop looks like an announcer's: the shape matters, not the size."""
    K = len(f0)
    if np.isfinite(f0).sum() >= 3:
        lo, hi = np.nanpercentile(f0, [5, 95])
        f0 = np.hstack([f0, (f0 - np.nanmedian(f0)) / max(hi - lo, 1.0)])[: K * 2]
    else:
        f0 = np.hstack([f0, f0])
    rng_feat = [
        np.nanmax(f0[:K]) - np.nanmin(f0[:K]) if np.isfinite(f0[:K]).any() else np.nan
    ]
    norm = f0[K:]
    f0 = f0[:K]
    slope = np.diff(f0)
    mm = np.full(6, np.nan, dtype=np.float32)
    edges = np.linspace(0, K, morae + 1).astype(int)
    for j in range(morae):
        seg = f0[edges[j] : edges[j + 1]]
        if np.isfinite(seg).any():
            mm[j] = np.nanmean(seg)
    mmn = np.full(6, np.nan, dtype=np.float32)
    for j in range(morae):
        seg = norm[edges[j] : edges[j + 1]]
        if np.isfinite(seg).any():
            mmn[j] = np.nanmean(seg)
    return np.hstack(
        [
            f0,
            slope,
            norm,
            np.diff(norm),
            db,
            mm,
            np.diff(mm),
            mmn,
            np.diff(mmn),
            [morae, dur, dur / morae],
            rng_feat,
        ]
    ).astype(np.float32)
