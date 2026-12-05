# Pitch-accent detection from audio (JAP-46)

Research code, not part of the server. It tries to answer: given a recording
of a word, where does the pitch drop?

## Method

- `extract.py` takes every dictionary clip with an unambiguous single pitch
  label (about 196k clips) and extracts its F0 contour with Praat
  (`parselmouth`), plus its intensity contour, over the speech span. Output
  is `features.npz` (about 50MB). Takes about 10 min on 14 cores.
- `contour.py` holds the shared contour extraction and feature vector. Each
  contour is also normalised by the clip's own pitch range, and averaged per
  mora by splitting the speech span into equal parts.
- `eval2.py` uses gradient boosting to classify where the drop is: `1`..`N-1`,
  or `flat`. Heiban [0] and odaka [N] sound the same on an isolated word, so
  they share the `flat` class. It is evaluated **leave-one-dictionary-out**:
  trained on two dictionaries' speakers and tested on the third.
  `--noaug` turns off range-compression augmentation; `--final` saves
  `model.pkl`.

```sh
uv venv .venv && uv pip install -p .venv/bin/python praat-parselmouth numpy scikit-learn
.venv/bin/python extract.py && .venv/bin/python eval2.py
```

## Results (2026-12-05), 2-6 morae

Verification task: given the pitch the dictionaries expect, does the clip
match? "Wrong-pass" means a clip with a different pitch is accepted.

| Held-out speaker | Right clip passes (P≥0.95) | Wrong clip passes |
|---|---|---|
| shinmeikai8 | 81% | 0.65% |
| daijisen | 79% | 0.49% |
| nhk16 | 79% | 0.59% |

That's 99%+ on **announcer-style dictionary audio**. But:

1. **It doesn't transfer to other speakers.** On the user's
   JapanesePod101/Yomitan clips it heard about 13% as "flat", including
   textbook [1] words like いつも, もっと and タクシー. The contours show the
   drop is there but much gentler: about 8 semitones against 12-20 for the
   announcers. Halving the test speaker's pitch range pushes wrong-pass to
   3-10%. Range-compression augmentation makes it robust to that (about 1%)
   but costs precision on normal recordings (1-2% wrong-pass).
2. **It can't overrule the dictionaries.** About 1-1.5% of each
   dictionary's clips confidently contradict their own label. For most of
   these, the other two dictionaries agree with the label rather than the
   detector (shinmeikai8: 387 to 34; nhk16: 483 to 4). So most of the flags
   are detector errors or bad recordings, and this can't tell which.

## Next steps, if continued

- Proper mora alignment instead of equal splitting: a forced aligner, or
  per-mora segmentation from intensity and voicing. Devoiced vowels and っ
  currently blur the per-mora means.
- A pretrained speech model (wav2vec2/HuBERT, Japanese) fine-tuned on the
  196k labelled clips. It is likely to be far more robust to speaker and
  recording differences.
- A small hand-checked set of non-announcer clips to measure transfer
  honestly. Without it, out-of-domain precision can't be known.
