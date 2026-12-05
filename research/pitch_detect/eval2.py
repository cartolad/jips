"""Held-out-speaker verification eval with range normalisation + compression augmentation."""

import sys
import warnings
import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from contour import features

warnings.filterwarnings("ignore")

d = np.load("features.npz")
rng = np.random.default_rng(0)
m = (d["morae"] >= 2) & (d["morae"] <= 6)
dic, mo, P = d["dict"][m], d["morae"][m], d["pitch"][m]
F0, DB, DUR = d["f0"][m], d["db"][m], d["dur"][m]
y = np.array(["flat" if p == 0 or p == n else str(p) for p, n in zip(P, mo)])
X = np.stack([features(f, b, n, t) for f, b, n, t in zip(F0, DB, mo, DUR)])
AUG = "--noaug" not in sys.argv
if AUG:
    s = rng.uniform(0.35, 1.0, len(F0))[:, None]
    Xa = np.stack([features(f, b, n, t) for f, b, n, t in zip(F0 * s, DB, mo, DUR)])


def fit(train):
    if AUG:
        return HistGradientBoostingClassifier(
            max_iter=400, max_leaf_nodes=63, random_state=0
        ).fit(np.vstack([X[train], Xa[train]]), np.hstack([y[train], y[train]]))
    return HistGradientBoostingClassifier(
        max_iter=400, max_leaf_nodes=63, random_state=0
    ).fit(X[train], y[train])


if __name__ == "__main__" and "--final" not in sys.argv:
    for held in ["shinmeikai8", "daijisen", "nhk16"]:
        tr, te = dic != held, dic == held
        clf = fit(tr)
        cls = list(clf.classes_)
        Pt = clf.predict_proba(X[te])
        # also test on the held-out speaker with compressed range (simulating a calmer speaker)
        Pc = clf.predict_proba(
            np.stack(
                [
                    features(f * 0.5, b, n, t)
                    for f, b, n, t in zip(F0[te], DB[te], mo[te], DUR[te])
                ]
            )
        )
        yt, nt = y[te], mo[te]
        wrong = [
            rng.choice([c for c in ["flat"] + [str(k) for k in range(1, n)] if c != t])
            for n, t in zip(nt, yt)
        ]
        for nm, PP in (("as recorded", Pt), ("range halved", Pc)):
            pr = np.array([PP[i, cls.index(yt[i])] for i in range(len(yt))])
            pw = np.array([PP[i, cls.index(w)] for i, w in enumerate(wrong)])
            print(
                f"{held:12} {nm:13} P>=0.95: right-pass={(pr >= 0.95).mean():.3f} WRONG-pass={(pw >= 0.95).mean():.4f} | P>=0.9: right={(pr >= 0.9).mean():.3f} WRONG={(pw >= 0.9).mean():.4f}"
            )
if "--final" in sys.argv:
    import pickle

    clf = fit(np.ones(len(y), bool))
    pickle.dump(clf, open("model.pkl", "wb"))
    print("saved final model")
