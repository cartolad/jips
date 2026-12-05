"""Extract F0 + intensity contours for every unambiguously labelled clip.

Output: features.npz with per-clip dict, id, reading, morae, pitch,
f0 (K points, semitones re clip median over voiced frames, NaN unvoiced),
db (K points, intensity re clip max), speech duration.
"""

import json
import os
import sqlite3
import sys
import tempfile
from collections import defaultdict
from multiprocessing import Pool
import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from jips.zipmedia import ZipMedia  # stdlib-only
from jips.pitch import morae

D = os.environ.get(
    "JIPS_DICT_DIR", os.path.join(os.path.dirname(__file__), "..", "..", "dicts")
)
K = 40
DICTS = {
    "nhk16": "nhk16/media/",
    "daijisen": "daijisen/media/",
    "shinmeikai8": "shinmeikai8/media/",
}


def kana(s):
    return bool(s) and all("ぁ" <= c <= "ヿ" and c != "・" for c in s)


def labels():
    """(dict, media name) -> (reading, pitch:int), only when unambiguous."""
    seen = defaultdict(set)
    nhk = sqlite3.connect(f"file:{D}/nhk16.sqlite3?mode=ro", uri=True)
    for (e,) in nhk.execute("select entry from entries"):
        e = json.loads(e)
        if e["type"] != "headword":
            continue
        for a in e["accents"]:
            if a["notStandardButPermissible"] or len(a["accent"]) != 1:
                continue
            seen[("nhk16", a["soundFile"])].add(
                (e["kana"], a["accent"][0]["pitchAccent"])
            )
    for name in ("daijisen", "shinmeikai8"):
        c = sqlite3.connect(f"file:{D}/{name}.sqlite3?mode=ro", uri=True)
        for cid, ext, reading, pitch in c.execute(
            "select distinct id, ext, reading, pitch from headwords"
        ):
            if "+" in cid or not pitch or not pitch.isdigit():
                continue
            media = cid + (".mp3" if name == "daijisen" else "." + ext)
            seen[(name, media)].add((reading, int(pitch)))
    out = {}
    for k, v in seen.items():
        if len(v) == 1:
            ((r, p),) = v
            if kana(r) and p <= len(morae(r)):
                out[k] = (r, p)
    return out


_media = {}


def work(item):
    import parselmouth

    (name, media), (reading, pitch) = item
    if name not in _media:
        _media[name] = ZipMedia(f"{D}/{name}.zip", DICTS[name])
    data = _media[name].read(media)
    if data is None:
        return None
    with tempfile.NamedTemporaryFile(suffix="." + media.rsplit(".", 1)[1]) as f:
        f.write(data)
        f.flush()
        try:
            snd = parselmouth.Sound(f.name)
        except Exception:
            return None
    snd = snd.convert_to_mono() if snd.n_channels > 1 else snd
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
    grid = np.linspace(t0, t1, K)
    voiced = f0 > 0
    if voiced.sum() < 5:
        return None
    med = np.median(f0[voiced])
    st = np.where(voiced, 12 * np.log2(np.where(voiced, f0, 1) / med), np.nan)
    idx = np.clip(np.searchsorted(t_p, grid), 0, len(st) - 1)
    f0g = st[idx]
    dbg = np.interp(grid, t_i, db) - db.max()
    return (
        name,
        media,
        reading,
        len(morae(reading)),
        pitch,
        f0g.astype(np.float32),
        dbg.astype(np.float32),
        float(t1 - t0),
    )


if __name__ == "__main__":
    L = labels()
    items = sorted(L.items())
    if len(sys.argv) > 1:
        items = items[:: int(sys.argv[1])]
    print(len(items), "labelled clips", flush=True)
    with Pool(14) as pool:
        rows = [r for r in pool.imap_unordered(work, items, chunksize=64) if r]
    print(len(rows), "extracted", flush=True)
    cols = list(zip(*rows))
    np.savez_compressed(
        "features.npz",
        dict=np.array(cols[0]),
        media=np.array(cols[1]),
        reading=np.array(cols[2]),
        morae=np.array(cols[3]),
        pitch=np.array(cols[4]),
        f0=np.stack(cols[5]),
        db=np.stack(cols[6]),
        dur=np.array(cols[7]),
    )
