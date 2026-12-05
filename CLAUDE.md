# jips

## Project Overview

jips is a local HTTP audio server that serves Japanese word pronunciations for use with [Yomitan](https://yomitan.wiki/) and similar immersion learning tools. It reads audio from locally-stored dictionary ZIP files (NHK16, Daijisen, Shinmeikai 8) and exposes them over a simple Flask/Gunicorn HTTP API on port 1989.

## Architecture

- `jips/audioserver.py` — Flask app and routes (`/audio.json`, `/utterances/<dict>/<id>.<ext>`, `/stats`, `/ok`, `/`). Loads every recognised ZIP in the dict dir at import time (`load_dicts`). The dict dir is `dicts/` unless `JIPS_DICT_DIR` is set. Source names look like `[nhk16] 箸 は＼し [1]`: the reading with its downstep marked (`jips/pitch.py`: ＼ after the mora where the pitch drops, ￣ for heiban [0]), then the pitch number in brackets, `1,0` for alternatives, `2+0` for phrases with two accent units, none if unknown. `_rank_utterances` orders clips because Yomitan auto-plays the first: flagged-ambiguous clips last, then by `SOURCE_TIERS` (tier 1 nhk16/daijisen before tier 2 shinmeikai8), then clips whose pitch more other dicts agree with, then a shuffle of dicts seeded by the term and reading.
- `jips/dictclient.py` — `DictClient` ABC, `Utterance` dataclass, and two clients:
  - `NHK16Client` — `nhk16.zip` (`nhk16/entries.json`)
  - `IndexJsonClient` — the version-2 `index.json` format (`daijisen.zip`, `shinmeikai8.zip`)
  - Each client builds a sibling `<stem>.sqlite3` index on first load. **Delete it after replacing a ZIP.**
- `jips/zipmedia.py` — `ZipMedia`: reads the ZIP's file index once at startup, then serves a member with a positioned read and an in-memory inflate (~0.2ms, vs ~14ms for `unzip`, which rescans the whole index for each of the 60–100k members)
- `jips/enums.py` — `AudioFormat` enum (MP3/OGG)
- `jips/templates/index.html` — web UI: lookup with playable clips and pitch patterns, dictionary stats, Yomitan setup. Styled with Pico CSS kept in the repo at `jips/static/pico/` (no CDN, so it works offline)
- `bin/audioserver` — launches gunicorn on port 1989 with `--preload`: the master builds indexes and reads ZIP directories once, then forks 2 workers. State opened at import must be fork-safe (`ZipMedia` uses `os.pread`; `DictClient._db()` keys sqlite connections by pid)

## How Yomitan calls us

Yomitan's "Custom URL (JSON)" source substitutes only `{term}`, `{reading}` and `{language}` (see `_getCustomUrl` in Yomitan's `ext/js/media/audio-downloader.js`). **No pitch or part of speech is sent**, so the correct audio must be chosen from term + reading alone. For kana-only words Yomitan sends `term == reading`, and loanwords arrive in katakana. Yomitan plays the first source in the response by default, so ordering matters.

The response must validate against Yomitan's `custom-audio-list-schema.json`. A copy is in `tests/test-data/` and matches upstream as of 2026-12.

## Dictionary Data

`dicts/` holds large, copyrighted ZIPs and is **not tracked in git**. Never dump or `cat` these files. Small read-only structural queries are fine: key names, counts, a few sample entries via `sqlite3`/`zipfile` in Python. Known formats:

- **nhk16.zip** — `nhk16/entries.json`: a list of entries with `kana` (hiragana, katakana for loanwords), `kanji` (list; **empty for kana-only words**; occasionally one comma-joined string like `"是，之，此"`, which the index splits), `type` (`headword`, `compund` [sic], `reference`, `counter`; only `headword` entries have audio, and `reference` entries point to a different pronunciation), `usage`, and `accents[]` of `{soundFile, notStandardButPermissible, accent: [{pitchAccent, pronunciation, ...}]}`. Media: `nhk16/media/<soundFile>`. One (kana, kanji) pair can have several `headword` entries. When their pitches differ (e.g. お盆, あした), the pitch depends on meaning: those clips are returned with NHK's `usage` example in the name and flagged `ambiguous`, which `/audio.json` sorts after all other sources.
- **daijisen.zip / shinmeikai8.zip** — `<name>/index.json` with `meta` (`media_dir: "media"`), `headwords` (headword → list of file refs) and `files` (ref → `{kana_reading, pitch_number, pitch_pattern}`). **Kana headwords list every homophone's clips** (e.g. `はし` → 橋/箸/端 with pitches 2/1/0). So `IndexJsonClient` uses a kana headword (for a kana term, or as a fallback when the kanji spelling isn't a headword) only if its clips share one pitch or all belong to one kanji headword; otherwise it returns nothing rather than risk a wrong pitch. `pitch_number` is an opaque string: `"0"`, `"1,0"` or `"?"`. Daijisen refs end `.ogg` but the shipped media is `.mp3`. About 1.9k daijisen refs join two clip ids with `+`: each is its own media file holding two recordings with about a second of silence between them (the word said twice, or another word after it). `IndexJsonClient` never offers them, but their pitch data still counts and `/utterances` still serves them.

## Tests

- `tests/fakedicts.py` builds tiny fake versions of all three ZIPs that copy the real layouts and edge cases. `tests/test_audioserver.py` runs against these fakes, which is what runs in CI.
- `tests/test_real_dicts.py` runs against the real `dicts/` and is skipped automatically when the ZIPs are absent. Run it locally before trusting a lookup change.
- Known bugs are recorded as `xfail(strict=True)` tests. Fixing one makes it XPASS and fail the run, so remove the marker as part of the fix.
- When fixing a lookup bug, add the case to the fakes (and a real-data test if the word is known).

## Dev Commands

```sh
uv run tox                   # canonical: runs lint + test environments
uv run tox -e test           # tests only
uv run tox -e lint           # lint only
.tox/test/bin/python -m pytest -q        # run tests directly (after tox has set up the env)
JIPS_DICT_DIR=/some/empty/dir .tox/test/bin/python -m pytest -q   # simulate CI (no real dicts)
.tox/lint/bin/ruff check .   # lint directly
.tox/test/bin/python scripts/audit_lookups.py   # run ~190k real lookups; per-dict coverage counts (~1 min)
```

Docker is also available:

```sh
docker compose up --build -d  # runs on port 1989
```

## Permitted Bash Commands

Mirrors `.claude/settings.local.json`:

- `uv run tox` / `uv run tox *`
- `.tox/*/bin/python -m pytest *`
- `.tox/*/bin/mypy *`
- `.tox/*/bin/ruff *`

## Key Conventions

- Python 3.14, managed with `uv`
- Ruff for linting and formatting (defaults; no separate config file)
- pytest + pytest-flask for tests
- CI: GitHub Actions (`.github/workflows/ci.yml`) runs `uv run tox` on pushes to main and on PRs

## Correctness principle

The user can't judge pitch by ear, so a wrong-pitch clip is worse than no clip. When a lookup can't be resolved to one word (homophones under a kana headword, kana term vs kanji entries), return nothing from that dict. When the pitch depends on a meaning Yomitan doesn't send, return the clips labelled and sorted last. A clip reached through a kana headword belongs to some kanji spelling (ため's only shinmeikai8 clip is 溜め's): `find_utterances` drops it when any dict knows another spelling of that reading with a different pitch (為 [2]), since the kana term could mean either. Check every lookup change with `scripts/audit_lookups.py` before and after; both scripts and `/audio.json` go through `find_utterances`.

`scripts/anki_audio_audit.py` audits an Anki deck's audio against jips. It is strictly read-only: an AnkiConnect action allowlist, and media files are only read. **Never write to the user's Anki collection without explicit approval.**
