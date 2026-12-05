"""Audit lookups against the real dictionaries.

Builds a corpus of (term, reading) queries from every headword the
dictionaries know about - the kind of pairs Yomitan sends - runs each through
the same clients the server uses, and reports how many queries each dict
answers. Use it to measure the effect of a lookup change:

    .tox/test/bin/python scripts/audit_lookups.py [--json out.json]
"""

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import logging  # noqa: E402

logging.disable(logging.WARNING)

from jips.audioserver import dicts, find_utterances  # noqa: E402


def corpus() -> set[tuple[str, str]]:
    queries: set[tuple[str, str]] = set()
    nhk = dicts.get("nhk16")
    if nhk is not None:
        with sqlite3.connect(nhk.index_path) as conn:
            for (entry,) in conn.execute("SELECT entry FROM entries"):
                entry = json.loads(entry)
                if "〜" in entry["kana"]:
                    continue
                kana = entry["kana"]
                for kanji in entry["kanji"] or [kana]:
                    queries.add((kanji, kana))
    for name, client in dicts.items():
        if name == "nhk16":
            continue
        with sqlite3.connect(client.index_path) as conn:
            for headword, reading in conn.execute(
                "SELECT DISTINCT headword, reading FROM headwords WHERE reading IS NOT NULL"
            ):
                queries.add((headword, reading))
    return queries


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", type=Path, help="write per-dict counts here")
    args = parser.parse_args()

    queries = sorted(corpus())
    answered: Counter[str] = Counter()
    utterances: Counter[str] = Counter()
    pitch_by_meaning: Counter[str] = Counter()
    errors: Counter[str] = Counter()
    any_answer = 0
    # lookups answered with known pitch by 2+ dicts, and of those, how many
    # have the auto-played (first) clip's pitch shared by no other dict
    compared = 0
    first_unconfirmed = 0
    unconfirmed_examples = []
    for term, reading in queries:
        try:
            found_all = find_utterances(term, reading)
        except Exception:
            errors["any"] += 1
            continue
        by_dict: dict[str, list] = {}
        for u in found_all:
            by_dict.setdefault(u.source_dict, []).append(u)
        for name, found in by_dict.items():
            answered[name] += 1
            pitch_by_meaning[name] += any(u.ambiguous for u in found)
            utterances[name] += len(found)
        any_answer += bool(found_all)
        with_pitch = {u.source_dict for u in found_all if u.pitch_numbers()}
        if len(with_pitch) >= 2:
            compared += 1
            first = found_all[0]
            if not any(
                first.pitch_numbers() & u.pitch_numbers()
                for u in found_all
                if u.source_dict != first.source_dict
            ):
                first_unconfirmed += 1
                if len(unconfirmed_examples) < 50:
                    unconfirmed_examples.append(
                        [term, reading, sorted({f"{u.source_dict}:{u.pitch}" for u in found_all})]
                    )

    result = {
        "queries": len(queries),
        "answered_by_any": any_answer,
        "compared_across_dicts": compared,
        "first_clip_pitch_unconfirmed": first_unconfirmed,
        "unconfirmed_examples": unconfirmed_examples,
        "per_dict": {
            name: {
                "answered": answered[name],
                "utterances": utterances[name],
                "pitch_depends_on_meaning": pitch_by_meaning[name],
                "errors": errors["any"],
            }
            for name in sorted(dicts)
        },
    }
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if args.json:
        args.json.write_text(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
