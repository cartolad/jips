from pathlib import Path
from datetime import timedelta
from logging import getLogger
import functools
import hashlib
import os
import random

from jips.enums import AudioFormat
from jips.pitch import pitch_pattern
from jips.dictclient import (
    AudioNotFoundException,
    DictClient,
    IndexJsonClient,
    InvalidIDException,
    NHK16Client,
    Utterance,
)

from flask import Flask, abort, request, url_for, send_file, render_template

audioserver = Flask(__name__)

logger = getLogger(__name__)

ONE_YEAR_IN_SECONDS = int(timedelta(days=366).total_seconds())

DEFAULT_DICT_DIR = (Path(__file__).parent.parent / "dicts").resolve()

dict_dir = Path(os.environ.get("JIPS_DICT_DIR", DEFAULT_DICT_DIR)).resolve()


def get_dict_client(path: Path) -> DictClient | None:
    if path.name == "nhk16.zip":
        return NHK16Client(path)
    elif path.name in ("shinmeikai8.zip", "daijisen.zip"):
        return IndexJsonClient(path)
    else:
        return None


def load_dicts(directory: Path) -> dict[str, DictClient]:
    loaded = {}
    for dict_path in sorted(directory.glob("*.zip")):
        dict_client = get_dict_client(dict_path)
        if dict_client is not None:
            loaded[dict_path.stem] = dict_client
    return loaded


dicts = load_dicts(dict_dir)

# Tier 1 sources are the highest-quality audio (nhk16, daijisen). Yomitan
# plays the first source in the list by default, so tier-1 sources must always
# precede tier-2 (shinmeikai8). Within a tier the order is a deterministic
# shuffle seeded by the lookup, so no single tier-1 dict is always first.
SOURCE_TIERS = {"nhk16": 1, "daijisen": 1, "shinmeikai8": 2}


def _lookup_seed(term: str, reading: str) -> int:
    digest = hashlib.blake2b(f"{term}\0{reading}".encode(), digest_size=8)
    return int.from_bytes(digest.digest(), "big")


def _ordered_dict_clients(term: str, reading: str) -> list[DictClient]:
    by_tier: dict[int, list[DictClient]] = {}
    for client in sorted(dicts.values(), key=lambda c: c.name):
        by_tier.setdefault(SOURCE_TIERS.get(client.name, 99), []).append(client)

    rng = random.Random(_lookup_seed(term, reading))
    ordered = []
    for tier in sorted(by_tier):
        tier_clients = by_tier[tier]
        if len(tier_clients) > 1:
            rng.shuffle(tier_clients)
        ordered.extend(tier_clients)
    return ordered


def _source_name(u: Utterance) -> str:
    """e.g. "[nhk16] 箸 は＼し [1]", "[nhk16] あした あした￣ [0] (〜行われる)"."""
    name = f"[{u.source_dict}] {u.expression}"
    pattern = pitch_pattern(u.reading, u.pitch)
    if pattern is not None:
        name += f" {pattern}"
    if u.pitch is not None:
        name += f" [{u.pitch}]"
    if u.note:
        name += f" ({u.note})"
    return name


def _drop_contradicted(utterances: list[Utterance], reading: str) -> list[Utterance]:
    """Drop clips reached through a kana headword when another word with the
    same reading has a different pitch, in any dict.

    shinmeikai8's kana headword ため holds only 溜め's clip [0]; it agrees with
    itself, but 為 (ため) is [2], and the kana term could mean either. Clips
    whose pitch every other spelling of the reading shares are kept.
    """
    if not any(u.owners for u in utterances):
        return utterances
    spellings: dict[str, set[int]] = {}
    for client in dicts.values():
        for spelling, pitches in client.pitches_by_spelling(reading).items():
            spellings.setdefault(spelling, set()).update(pitches)

    def contradicted(u: Utterance) -> bool:
        return any(
            pitches and not (pitches & u.pitch_numbers())
            for spelling, pitches in spellings.items()
            if spelling not in u.owners
        )

    return [u for u in utterances if not (u.owners and contradicted(u))]


def _rank_utterances(utterances: list[Utterance]) -> list[Utterance]:
    """Order utterances so the one Yomitan auto-plays is the safest bet.

    Expects utterances in _ordered_dict_clients order and keeps it as the
    final tie-break. Before that:

    1. Clips flagged ambiguous (pitch depends on a meaning Yomitan doesn't
       send) go last.
    2. Higher-quality tiers come first.
    3. Within a tier, clips whose pitch more of the other dicts agree with
       come first, so a dict that disagrees with the rest isn't auto-played.
    """

    def agreement(u: Utterance) -> int:
        pitches = u.pitch_numbers()
        if not pitches:
            return 0
        return len(
            {
                other.source_dict
                for other in utterances
                if other.source_dict != u.source_dict
                and pitches & other.pitch_numbers()
            }
        )

    return sorted(
        utterances,
        key=lambda u: (
            u.ambiguous,
            SOURCE_TIERS.get(u.source_dict, 99),
            -agreement(u),
        ),
    )


def find_utterances(term: str, reading: str) -> list[Utterance]:
    """Everything /audio.json returns for a lookup, best first."""
    utterances = [
        utterance
        for dict_client in _ordered_dict_clients(term, reading)
        for utterance in dict_client.get_utterances(term, reading)
    ]
    return _rank_utterances(_drop_contradicted(utterances, reading))


@functools.cache
def _client_stats(client: DictClient) -> dict:
    # several hundred ms on the real dicts, and fixed while the server runs
    return client.stats()


@audioserver.route("/")
def index():
    term = request.args.get("term", "").strip()
    reading = request.args.get("reading", "").strip() or term
    results = None
    if term:
        results = [
            {
                "source": u.source_dict,
                "tier": SOURCE_TIERS.get(u.source_dict, 99),
                "name": _source_name(u),
                "pattern": pitch_pattern(u.reading, u.pitch),
                "pitch": u.pitch,
                "note": u.note,
                "ambiguous": u.ambiguous,
                "url": url_for(
                    "utterance_file",
                    dict_name=u.source_dict,
                    internal_id=u.source_dict_id,
                    ext=u.audio_format.value,
                ),
            }
            for u in find_utterances(term, reading)
        ]
    return render_template(
        "index.html",
        term=term,
        reading=reading if term else "",
        results=results,
        stats={name: _client_stats(client) for name, client in dicts.items()},
        tiers=SOURCE_TIERS,
        yomitan_url=url_for("audio_json", _external=True) + "?term={term}&reading={reading}",
    )


@audioserver.route("/ok")
def ok():
    return {"ok": True}


@audioserver.route("/stats")
def stats():
    return {name: _client_stats(client) for name, client in dicts.items()}


@audioserver.route("/audio.json")
def audio_json():
    term = request.args["term"]
    reading = request.args["reading"]

    audio_sources = [
        {
            "name": _source_name(u),
            "url": url_for(
                "utterance_file",
                dict_name=u.source_dict,
                internal_id=u.source_dict_id,
                ext=u.audio_format.value,
                _external=True,
            ),
        }
        for u in find_utterances(term, reading)
    ]
    return {"type": "audioSourceList", "audioSources": audio_sources}


@audioserver.route("/utterances/<dict_name>/<internal_id>.<ext>")
def utterance_file(dict_name: str, internal_id: str, ext: str):
    dict_client = dicts.get(dict_name)
    if dict_client is None:
        abort(404)
    try:
        audio_format = AudioFormat(ext)
    except ValueError:
        abort(404)
    try:
        audio = dict_client.get_audio_by_id(internal_id)
    except InvalidIDException:
        return "invalid id", 400
    except AudioNotFoundException:
        abort(404)
    return send_file(
        audio, mimetype=audio_format.mimetype(), max_age=ONE_YEAR_IN_SECONDS
    )
