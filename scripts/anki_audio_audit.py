"""Read-only audit of the word audio in an Anki collection.

Identifies each note's audio file by content (size + CRC32) against every
clip in the dictionary ZIPs, then compares it with what jips returns today
for the note's expression and reading. Never writes to Anki: AnkiConnect is
only called with read-only actions, and media files are only read.

    .tox/test/bin/python scripts/anki_audio_audit.py \\
        --query '"deck:Master deck::Japanese::Vocab*"' --out report.json

Verdicts compare the clip's pitch (from the dictionary it came from) with
the clips jips returns now for the note's expression and reading. Pitch is
what matters: a clip recorded for a different spelling of the same word, or
even a homophone with the same pitch, sounds right. Worst first:

- pitch-differs: no clip jips returns now has this pitch. Most likely the
  card got a homophone's audio (the old bug) - e.g. 詰まり [3] on a つまり
  "in other words" [1] card
- unverifiable: jips returns nothing now for this expression + reading (it
  won't guess between homophones), so the clip can't be checked; the report
  says what jips gives for each word the clip belongs to
- alternative: some clip jips returns has this pitch, but not the first
  one (a variant, or a pitch that depends on meaning)
- ok: same pitch as jips's first choice
- not-a-dictionary-clip: custom/Forvo/other audio, for pitch checking later
- no-audio / missing-file
"""

import argparse
import json
import logging
import re
import sqlite3
import sys
import urllib.request
import zlib
from collections import Counter, defaultdict
from pathlib import Path
from zipfile import ZipFile

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

logging.disable(logging.WARNING)

from jips.audioserver import dicts, find_utterances  # noqa: E402
from jips.dictclient import Utterance  # noqa: E402
from jips.enums import AudioFormat  # noqa: E402

READ_ONLY_ACTIONS = {"findNotes", "notesInfo", "getMediaDirPath"}
SOUND = re.compile(r"\[sound:([^\]]+)\]")
# Filenames that record the term + reading actually looked up:
# Jips_彼処_あそこ.mp3, NhkLocal_事_こと.mp3, memento_nhk16_愚か_おろか_愚か.mp3
LOOKUP_IN_FILENAME = [
    re.compile(r"^(?:Jips|NhkLocal)_(?P<term>[^_]+)_(?P<reading>[^_.]+)\."),
    re.compile(r"^memento_[^_]+_(?P<term>[^_]*)_(?P<reading>[^_]+)_"),
]
VERDICT_ORDER = [
    "pitch-differs",
    "unverifiable",
    "alternative",
    "ok",
    "not-a-dictionary-clip",
    "missing-file",
    "no-audio",
]


def anki(action: str, **params):
    if action not in READ_ONLY_ACTIONS:
        raise PermissionError(f"refusing non-read-only AnkiConnect action {action!r}")
    body = json.dumps({"action": action, "version": 6, "params": params}).encode()
    with urllib.request.urlopen("http://127.0.0.1:8765", body, timeout=120) as resp:
        result = json.load(resp)
    if result["error"]:
        raise RuntimeError(result["error"])
    return result["result"]


def clip_fingerprints() -> dict[tuple[int, int], list[tuple[str, str]]]:
    """(size, crc32) -> [(dict name, clip id)] for every media file."""
    prints = defaultdict(list)
    for name, client in dicts.items():
        prefix = f"{name}/media/"
        with ZipFile(client.zipfile_path) as zf:
            for info in zf.infolist():
                if info.filename.startswith(prefix):
                    stem = info.filename.removeprefix(prefix).rsplit(".", 1)[0]
                    prints[(info.file_size, info.CRC)].append((name, stem))
    return prints


def clip_facts() -> dict[tuple[str, str], dict]:
    """(dict, clip id) -> {"pitches": {...}, "words": {(spelling, reading)}}."""
    facts: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"pitches": set(), "words": set()}
    )
    for name, client in dicts.items():
        conn = sqlite3.connect(f"file:{client.index_path}?mode=ro", uri=True)
        if name == "nhk16":
            for (entry,) in conn.execute("SELECT entry FROM entries"):
                entry = json.loads(entry)
                if entry["type"] != "headword":
                    continue
                for accent in entry["accents"]:
                    key = (name, accent["soundFile"].removesuffix(".mp3"))
                    label = "+".join(str(p["pitchAccent"]) for p in accent["accent"])
                    facts[key]["pitches"].add(label)
                    for spelling in entry["kanji"] or [entry["kana"]]:
                        facts[key]["words"].add((spelling, entry["kana"]))
        else:
            for headword, clip_id, reading, pitch in conn.execute(
                "SELECT headword, id, reading, pitch FROM headwords"
            ):
                key = (name, clip_id)
                if pitch not in (None, "?"):
                    facts[key]["pitches"].add(pitch)
                facts[key]["words"].add((headword, reading))
        conn.close()
    return facts


def numbers(pitch_labels) -> frozenset[int]:
    found: set[int] = set()
    for label in pitch_labels:
        found |= Utterance("", "", AudioFormat.MP3, "", "", pitch=label).pitch_numbers()
    return frozenset(found)


def lookup(term: str, reading: str) -> list[Utterance]:
    """What /audio.json returns, in order."""
    return find_utterances(term, reading)


def audit_note(note, args, prints, facts, media_dir):
    fields = note["fields"]
    expression = fields[args.expression_field]["value"].strip()
    reading = fields[args.reading_field]["value"].strip()
    audio_value = fields[args.audio_field]["value"]
    row = {
        "noteId": note["noteId"],
        "expression": expression,
        "reading": reading,
        "audio": audio_value[:120],
    }
    sounds = SOUND.findall(audio_value)
    if not sounds:
        return row | {"verdict": "no-audio"}
    path = media_dir / sounds[0]
    if not path.is_file():
        return row | {"verdict": "missing-file"}
    data = path.read_bytes()
    matches = prints.get((len(data), zlib.crc32(data)), [])
    if not matches:
        return row | {"verdict": "not-a-dictionary-clip"}

    clip_pitches = set().union(*(facts[m]["pitches"] for m in matches))
    clip_words = set().union(*(facts[m]["words"] for m in matches))
    row |= {
        "clip": [f"{d}/{c}" for d, c in matches],
        "clip_pitch": sorted(clip_pitches),
        "clip_words": sorted(f"{w}({r})" for w, r in clip_words)[:8],
    }

    current = lookup(expression, reading)
    if not current:
        # The card may show a kana form while Yomitan looked up the kanji
        # one (the あそこ card's audio is Jips_彼処_あそこ.mp3): check against
        # the lookup that was actually made, if the filename records it.
        for pattern in LOOKUP_IN_FILENAME:
            if (m := pattern.match(sounds[0])) and m["term"]:
                current = lookup(m["term"], m["reading"])
                row["checked_as"] = f"{m['term']}({m['reading']})"
                break
    row["jips_now"] = [f"{u.source_dict}/{u.source_dict_id} [{u.pitch}]" for u in current]
    row["clip_is_this_word"] = any(w == expression for w, _ in clip_words)
    pitches = numbers(clip_pitches)

    if not current:
        verdict = "unverifiable"
        # what jips gives for each word the clip belongs to, as a hint
        row["if_the_word_is"] = {
            f"{w}({r})": [f"[{u.pitch}]" for u in lookup(w, r)][:3]
            for w, r in sorted(clip_words)
            if r == reading
        }
    elif matches[0] == (current[0].source_dict, current[0].source_dict_id) or (
        pitches & current[0].pitch_numbers()
    ):
        verdict = "ok"
    elif any(m in {(u.source_dict, u.source_dict_id) for u in current} for m in matches):
        verdict = "alternative"
    elif any(pitches & u.pitch_numbers() for u in current):
        verdict = "alternative"
    else:
        verdict = "pitch-differs"
    return row | {"verdict": verdict}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--query", required=True, help="Anki search for the notes")
    parser.add_argument("--expression-field", default="Expression")
    parser.add_argument("--reading-field", default="Reading")
    parser.add_argument("--audio-field", default="AudioWord")
    parser.add_argument("--out", type=Path, required=True, help="JSON report path")
    args = parser.parse_args()

    media_dir = Path(anki("getMediaDirPath"))
    notes = anki("notesInfo", notes=anki("findNotes", query=args.query))
    prints = clip_fingerprints()
    facts = clip_facts()

    rows = [audit_note(n, args, prints, facts, media_dir) for n in notes]
    rows.sort(key=lambda r: (VERDICT_ORDER.index(r["verdict"]), r["expression"]))
    counts = Counter(r["verdict"] for r in rows)
    args.out.write_text(
        json.dumps({"counts": counts, "notes": rows}, ensure_ascii=False, indent=1)
    )
    for verdict in VERDICT_ORDER:
        print(f"{counts.get(verdict, 0):6}  {verdict}")


if __name__ == "__main__":
    main()
