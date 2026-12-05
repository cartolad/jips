from abc import ABC, abstractmethod
from pathlib import Path
import sqlite3
import json
from zipfile import ZipFile
from logging import getLogger
from contextlib import closing
from dataclasses import dataclass
import io
import os
import threading
import re

from .enums import AudioFormat
from .zipmedia import ZipMedia

logger = getLogger(__name__)


@dataclass
class Utterance:
    source_dict: str
    source_dict_id: str
    audio_format: AudioFormat
    expression: str
    reading: str
    # Extra text shown in the source name, e.g. a usage example that tells
    # apart words whose pitch depends on meaning.
    note: str | None = None
    # True when the dict holds several candidates with different pitch for
    # this term + reading and can't tell which is meant.
    ambiguous: bool = False
    # Set when the clip was reached through a kana headword: the kanji
    # spellings it belongs to (ため's clip belongs to 溜め). The kana term may
    # mean another word, so /audio.json checks these against other dicts.
    owners: frozenset[str] = frozenset()
    # Pitch accent (downstep position) as shown to the user: "0", "1,0"
    # (alternatives) or "2+0" (a phrase with two accent units); None if
    # unknown.
    pitch: str | None = None

    def pitch_numbers(self) -> frozenset[int]:
        """The single-unit pitch numbers this clip may have, for comparing
        dicts. Empty for unknown pitch and for multi-unit phrases: NHK16's
        至れり尽くせり "3+3" (two accent units, two rises) and shinmeikai8's
        "3" (one drop for the whole phrase) describe different contours, so
        they are deliberately not treated as agreeing or disagreeing."""
        if self.pitch is None or "+" in self.pitch:
            return frozenset()
        return frozenset(int(p) for p in self.pitch.split(",") if p.isdigit())


class InvalidIDException(Exception):
    pass


class AudioNotFoundException(Exception):
    pass


def _is_kana(text: str) -> bool:
    """True if text is all hiragana/katakana (including ー and small kana)."""
    return bool(text) and all("\u3041" <= ch <= "\u30ff" for ch in text)


def _index_schema_version(index_path: Path) -> int | None:
    try:
        with closing(sqlite3.connect(index_path)) as conn:
            row = conn.execute("PRAGMA user_version").fetchone()
    except sqlite3.DatabaseError:
        return None
    return row[0] if row else None


class DictClient(ABC):
    name: str
    index_path: Path

    def _db(self) -> sqlite3.Connection:
        """A read-only connection to the index, reused per thread and
        process (gunicorn forks workers; connections must not cross a fork)."""
        key = (os.getpid(), threading.get_ident())
        conns = self.__dict__.setdefault("_conns", {})
        conn = conns.get(key)
        if conn is None:
            conn = sqlite3.connect(
                f"file:{self.index_path}?mode=ro", uri=True, check_same_thread=False
            )
            conns[key] = conn
        return conn

    def close(self) -> None:
        for conn in self.__dict__.pop("_conns", {}).values():
            conn.close()

    @abstractmethod
    def stats(self) -> dict:
        ...

    @abstractmethod
    def get_utterances(self, expression: str, reading: str) -> list[Utterance]:
        ...

    @abstractmethod
    def get_audio_by_id(self, internal_id: str):
        ...

    @abstractmethod
    def pitches_by_spelling(self, reading: str) -> dict[str, frozenset[int]]:
        """Every kanji spelling this dict has with ``reading``, and its
        single-unit pitch numbers (empty if unknown)."""
        ...


class NHK16Client(DictClient):
    """This client is for the nhk16.zip format - with an "entries.json" file."""

    # Bump when the on-disk index schema or entry normalisation changes so
    # stale caches rebuild.
    _SCHEMA_VERSION = 2

    # NHK16 sometimes stores alternative spellings as one string joined with a
    # fullwidth comma ("係，掛"). "・" is not split: it joins the parts of a
    # single name (韓国・朝鮮語).
    _KANJI_SEPARATOR = "，"

    def __init__(self, zipfile_path: Path):
        self.name = "nhk16"
        self.zipfile_path = zipfile_path
        self.index_path = self.zipfile_path.parent / f"{self.zipfile_path.stem}.sqlite3"
        self._ensure_index()
        self.media = ZipMedia(zipfile_path, "nhk16/media/")
        self.internal_id_regex = re.compile("^[0-9]+$")

    @classmethod
    def _normalise_entry(cls, entry: dict) -> dict:
        entry["kanji"] = [
            spelling
            for kanji in entry.get("kanji", [])
            for spelling in kanji.split(cls._KANJI_SEPARATOR)
            if spelling
        ]
        return entry

    def _ensure_index(self) -> None:
        if (
            self.index_path.exists()
            and _index_schema_version(self.index_path) == self._SCHEMA_VERSION
        ):
            logger.info("index found")
            return

        logger.info("index not found or outdated - building")
        stmt = "INSERT INTO entries (entry) VALUES (?);"
        create_table_stmt = """CREATE TABLE entries (
            entry JSON
        );"""

        index_1_stmt = (
            "CREATE INDEX idx_entries_kana ON entries (json_extract(entry, '$.kana'));"
        )

        temp_index_path = Path(f"{self.index_path}.{os.getpid()}")
        temp_index_path.unlink(missing_ok=True)
        with sqlite3.connect(temp_index_path) as conn:
            conn.execute(create_table_stmt)
            with ZipFile(self.zipfile_path) as zipfile:
                with zipfile.open("nhk16/entries.json") as entries_f:
                    entries = [
                        (json.dumps(self._normalise_entry(e)),)
                        for e in json.load(entries_f)
                    ]
                    conn.executemany(stmt, entries)
            conn.execute(index_1_stmt)
            conn.execute(f"PRAGMA user_version = {self._SCHEMA_VERSION}")
        conn.close()
        os.replace(temp_index_path, self.index_path)

    def stats(self) -> dict:
        # Words: distinct (reading, spelling) pairs among headwords with
        # audio; a kana-only word counts once under its kana.
        stmt = """
        WITH headwords AS (
          SELECT entry FROM entries
          WHERE json_extract(entry, '$.type') = 'headword'
            AND json_array_length(json_extract(entry, '$.accents')) > 0
        )
        SELECT
          (
            SELECT COUNT(*) FROM (
              SELECT json_extract(entry, '$.kana'), kanji.value
              FROM headwords, json_each(json_extract(entry, '$.kanji')) AS kanji
              UNION
              SELECT json_extract(entry, '$.kana'), json_extract(entry, '$.kana')
              FROM headwords
              WHERE json_array_length(json_extract(entry, '$.kanji')) = 0
            )
          ) AS distinct_words,
          (
            SELECT
              COUNT(DISTINCT json_extract(accents.value, '$.soundFile'))
            FROM
              entries,
              json_each(json_extract(entry, '$.accents')) AS accents
            WHERE
              json_extract(accents.value, '$.soundFile') IS NOT NULL
          ) AS distinct_sound_files;
        """
        with self._db() as conn:
            cur = conn.execute(stmt)
            row = cur.fetchone()
        return {
            "words": row[0],
            "sounds": row[1],
        }

    def get_utterances(self, expression: str, reading: str) -> list[Utterance]:
        # An entry matches if it lists the term among its spellings. Kana-only
        # entries have an empty kanji list; Yomitan sends term == reading for
        # those, so they match only then. A kanji term never matches a
        # kana-only entry, and a kana term never matches an entry with kanji:
        # either could be a homophone with a different pitch.
        stmt = """
        SELECT entry
        FROM entries
        WHERE
        json_extract(entry, '$.kana') = :reading
        AND (
          EXISTS (
            SELECT 1
            FROM json_each(json_extract(entry, '$.kanji'))
            WHERE json_each.value = :term
          )
          OR (
            :term = :reading
            AND json_array_length(json_extract(entry, '$.kanji')) = 0
          )
        );
        """
        with self._db() as conn:
            cur = conn.execute(stmt, {"term": expression, "reading": reading})
            entries = [json.loads(row[0]) for row in cur.fetchall()]

        # Only "headword" entries carry audio. "counter" and "reference"
        # entries have none, and a reference points at a different
        # pronunciation (おゆうや -> おゆや), so it is not followed.
        headwords = [e for e in entries if e.get("type") == "headword"]

        # Several headwords can share a term + reading. If they all have the
        # same pitch it doesn't matter which is meant; otherwise the pitch
        # depends on the meaning, which Yomitan doesn't send.
        pitch_sets = {self._pitches(h) for h in headwords}
        ambiguous = len(pitch_sets) > 1

        utterances = []
        seen_sound_files = set()
        for headword in headwords:
            for accent in headword.get("accents", []):
                if accent["notStandardButPermissible"]:
                    logger.debug(
                        "notStandardButPermissible set for %s (%s)", expression, reading
                    )
                    continue
                sound_file = accent["soundFile"]
                if sound_file in seen_sound_files:
                    continue
                seen_sound_files.add(sound_file)
                utterances.append(
                    Utterance(
                        "nhk16",
                        sound_file.removesuffix(".mp3"),
                        AudioFormat.MP3,
                        expression,
                        reading,
                        note=headword.get("usage") if ambiguous else None,
                        ambiguous=ambiguous,
                        pitch=self._accent_label(accent),
                    )
                )
        return utterances

    @staticmethod
    def _accent_label(accent: dict) -> str | None:
        parts = [str(part["pitchAccent"]) for part in accent.get("accent", [])]
        return "+".join(parts) or None

    @classmethod
    def _pitches(cls, headword: dict) -> frozenset[str | None]:
        return frozenset(
            cls._accent_label(accent)
            for accent in headword.get("accents", [])
            if not accent["notStandardButPermissible"]
        )

    def pitches_by_spelling(self, reading: str) -> dict[str, frozenset[int]]:
        stmt = "SELECT entry FROM entries WHERE json_extract(entry, '$.kana') = ?"
        with self._db() as conn:
            entries = [json.loads(row[0]) for row in conn.execute(stmt, (reading,))]
        found: dict[str, set[int]] = {}
        for entry in entries:
            if entry.get("type") != "headword":
                continue
            pitches = {
                accent["accent"][0]["pitchAccent"]
                for accent in entry.get("accents", [])
                if not accent["notStandardButPermissible"] and len(accent["accent"]) == 1
            }
            for spelling in entry.get("kanji", []):
                found.setdefault(spelling, set()).update(pitches)
        return {spelling: frozenset(p) for spelling, p in found.items()}

    def get_audio_by_id(self, internal_id: str):
        if not self.internal_id_regex.match(internal_id):
            raise InvalidIDException(f"invalid id: {internal_id}")
        audio = self.media.read(f"{internal_id}.mp3")
        if audio is None:
            raise AudioNotFoundException(f"no audio file found for id: {internal_id}")
        return io.BytesIO(audio)


class IndexJsonClient(DictClient):
    """Client for the version-2 "index.json" dictionary format (daijisen,
    shinmeikai8) - a per-dict media directory plus headword lookups."""

    # Bump when the on-disk index schema changes so stale caches rebuild.
    _SCHEMA_VERSION = 5

    def __init__(self, zipfile_path: Path):
        self.name = zipfile_path.stem
        self.zipfile_path = zipfile_path
        self.index_path = zipfile_path.parent / f"{zipfile_path.stem}.sqlite3"
        self.internal_id_regex = re.compile(r"^[A-Za-z0-9]+(\+[A-Za-z0-9]+)*$")
        self.media_dir = "media"
        self._ensure_index()
        self.media = ZipMedia(zipfile_path, f"{self.name}/{self.media_dir}/")

    def _ensure_index(self) -> None:
        if (
            self.index_path.exists()
            and _index_schema_version(self.index_path) == self._SCHEMA_VERSION
        ):
            logger.info("index found for %s", self.name)
            return

        logger.info("index not found or outdated for %s - building", self.name)

        # This index caches media-file resolution (daijisen refs are written
        # `.ogg` but the ZIP ships `.mp3`). Replacing a dictionary ZIP requires
        # deleting its sibling <stem>.sqlite3 index.
        temp_index_path = Path(f"{self.index_path}.{os.getpid()}")

        with ZipFile(self.zipfile_path) as zipfile:
            index_json = json.load(zipfile.open(f"{self.name}/index.json"))
            meta = index_json.get("meta", {})
            if meta.get("media_dir") != self.media_dir:
                logger.warning(
                    "index.json meta.media_dir %r differs from expected %r for %s",
                    meta.get("media_dir"),
                    self.media_dir,
                    self.name,
                )
            media_dir_prefix = f"{self.name}/{self.media_dir}/"
            media_files = {
                name.removeprefix(media_dir_prefix)
                for name in zipfile.namelist()
                if name.startswith(media_dir_prefix)
            }

            files = index_json.get("files", {})
            rows = []
            for headword, refs in index_json.get("headwords", {}).items():
                for ref in refs:
                    resolved = self._resolve_ref(ref, media_files)
                    if resolved is None:
                        logger.warning(
                            "unresolvable media ref %r for headword %r in %s",
                            ref,
                            headword,
                            self.name,
                        )
                        continue
                    media_file, internal_id, ext = resolved
                    # The reading disambiguates headwords shared by multiple
                    # readings (e.g. 柱: はしら / ちゅう / じゅう).
                    file_info = files.get(ref) or {}
                    reading = file_info.get("kana_reading")
                    # Opaque string: "0", "1,0" or "?" (unknown).
                    pitch = file_info.get("pitch_number")
                    rows.append((headword, internal_id, ext, reading, pitch))

        with sqlite3.connect(temp_index_path) as conn:
            conn.execute(
                "CREATE TABLE headwords (headword TEXT NOT NULL, id TEXT NOT NULL, "
                "ext TEXT NOT NULL, reading TEXT, pitch TEXT)"
            )
            conn.execute("CREATE INDEX idx_headwords_headword ON headwords (headword)")
            conn.execute(
                "CREATE INDEX idx_headwords_headword_reading "
                "ON headwords (headword, reading)"
            )
            # for _owners: which headwords list a given clip
            conn.execute("CREATE INDEX idx_headwords_id ON headwords (id, reading)")
            # for pitches_by_spelling
            conn.execute("CREATE INDEX idx_headwords_reading ON headwords (reading)")
            conn.executemany(
                "INSERT INTO headwords (headword, id, ext, reading, pitch) "
                "VALUES (?, ?, ?, ?, ?)",
                set(rows),
            )
            conn.execute(f"PRAGMA user_version = {self._SCHEMA_VERSION}")
        conn.close()
        os.replace(temp_index_path, self.index_path)

    def _resolve_ref(
        self, ref: str, media_files: set[str]
    ) -> tuple[str, str, str] | None:
        """Resolve an index.json media ref to an actual ZIP media file.

        Tries the ref basename as-is first, then with the extension swapped to
        each known AudioFormat value (daijisen refs are `.ogg` but the media
        files shipped are `.mp3`). Returns (media_file, internal_id, ext) or
        None if nothing in the ZIP matches.
        """
        candidates = [ref]
        base, _, _ = ref.rpartition(".")
        candidates.extend(f"{base}.{fmt.value}" for fmt in AudioFormat)

        for media_file in candidates:
            if media_file in media_files:
                internal_id, ext = media_file.rsplit(".", 1)
                return media_file, internal_id, ext
        return None

    def stats(self) -> dict:
        with self._db() as conn:
            row = conn.execute(
                "SELECT COUNT(DISTINCT headword), COUNT(DISTINCT id) FROM headwords"
            ).fetchone()
        return {"words": row[0], "sounds": row[1]}

    def get_utterances(self, expression: str, reading: str) -> list[Utterance]:
        # Match on both term and reading to disambiguate homographs that share
        # a headword but have different readings (e.g. 柱: はしら / ちゅう /
        # じゅう).
        rows = self._lookup_headword(expression, reading)
        via_kana_headword = not rows or _is_kana(expression)
        if via_kana_headword:
            # A kana headword lists the clips of every homophone (はし: 橋,
            # 箸, 端 with three different pitches), whether the term is kana
            # or we fall back to it because the kanji spelling isn't a
            # headword. Those clips may belong to a different word than the
            # one meant, so they are only used if they can't be wrong: they
            # all share one pitch, or they all belong to one word. Several
            # pitches under a kanji headword are variants of the same word.
            rows = rows or self._lookup_headword(reading, reading)
            owners = self._owners([internal_id for internal_id, _, _ in rows], reading)
            if len({pitch for _, _, pitch in rows}) > 1 and not set.intersection(
                *owners.values()
            ):
                logger.debug(
                    "%s: homophones with different pitch for %s (%s)",
                    self.name,
                    expression,
                    reading,
                )
                return []

        utterances = []
        for internal_id, ext, pitch in rows:
            if "+" in internal_id:
                # Daijisen's "+" refs are two recordings joined by about a
                # second of silence - the word said twice, or another word
                # after it. Not worth playing. (They still count above, and
                # in pitches_by_spelling: their pitch data is fine.)
                continue
            # AudioFormat enum values are lowercase, so use NAME lookup
            try:
                audio_format = AudioFormat[ext.upper()]
            except KeyError:
                logger.warning(
                    "unknown audio extension %r for %s (%s)", ext, expression, reading
                )
                continue
            utterances.append(
                Utterance(
                    self.name,
                    internal_id,
                    audio_format,
                    expression,
                    reading,
                    pitch=None if pitch in (None, "?") else pitch,
                    owners=frozenset(owners[internal_id]) if via_kana_headword else frozenset(),
                )
            )
        return utterances

    def _owners(self, internal_ids: list[str], reading: str) -> dict[str, set[str]]:
        """For each clip, the non-kana headwords that list it (the clips under
        だいじ all belong to 大事). Empty for a clip listed only under kana
        headwords - a word this dict writes in kana."""
        owners: dict[str, set[str]] = {internal_id: set() for internal_id in internal_ids}
        if not internal_ids:
            return owners
        placeholders = ",".join("?" * len(internal_ids))
        stmt = (
            "SELECT id, headword FROM headwords "
            f"WHERE reading = ? AND id IN ({placeholders})"
        )
        with self._db() as conn:
            for internal_id, headword in conn.execute(stmt, (reading, *internal_ids)):
                if not _is_kana(headword):
                    owners[internal_id].add(headword)
        return owners

    def pitches_by_spelling(self, reading: str) -> dict[str, frozenset[int]]:
        stmt = "SELECT headword, pitch FROM headwords WHERE reading = ?"
        found: dict[str, set[int]] = {}
        with self._db() as conn:
            for headword, pitch in conn.execute(stmt, (reading,)):
                if _is_kana(headword):
                    continue
                numbers = found.setdefault(headword, set())
                if pitch:
                    numbers.update(int(p) for p in pitch.split(",") if p.isdigit())
        return {spelling: frozenset(p) for spelling, p in found.items()}

    def _lookup_headword(
        self, headword: str, reading: str
    ) -> list[tuple[str, str, str | None]]:
        stmt = (
            "SELECT DISTINCT id, ext, pitch FROM headwords "
            "WHERE headword = ? AND reading = ? ORDER BY id"
        )
        with self._db() as conn:
            rows = conn.execute(stmt, (headword, reading)).fetchall()
        return [(row[0], row[1], row[2]) for row in rows]

    def get_audio_by_id(self, internal_id: str):
        if not self.internal_id_regex.match(internal_id):
            raise InvalidIDException(f"invalid id: {internal_id}")
        for fmt in AudioFormat:
            audio = self.media.read(f"{internal_id}.{fmt.value}")
            if audio is not None:
                return io.BytesIO(audio)
        raise AudioNotFoundException(f"no audio file found for id: {internal_id}")
