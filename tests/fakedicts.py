"""Tiny fake dictionaries that mirror the real on-disk formats.

The real dictionary ZIPs are large, copyrighted and not in git, so CI cannot
use them. These fakes reproduce the layout and the awkward cases observed in
the real data (homophones with different pitch, kana-only words, multiple
accents, ambiguous headwords, counter-only entries, comma-joined kanji) so the
lookup logic can be tested anywhere.

Layouts (as found in the real files):

- nhk16.zip: ``nhk16/entries.json`` (a list of entries) and
  ``nhk16/media/<soundFile>``. ``kana`` is hiragana for native words and
  katakana for loanwords; ``kanji`` is empty for kana-only words.
- daijisen.zip / shinmeikai8.zip: ``<name>/index.json`` with ``meta``,
  ``headwords`` (headword -> list of file refs) and ``files`` (file ref ->
  {kana_reading, pitch_pattern, pitch_number}), plus ``<name>/media/``.
  Daijisen refs end in ``.ogg`` but the media shipped is ``.mp3``; some refs
  join two clips with ``+``. Kana headwords list every homophone's clips.
"""

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile


def fake_mp3(label: str) -> bytes:
    # Starts with an ID3 tag header so it "looks like" an mp3 to the tests;
    # padded so deflate has something to compress.
    return b"ID3" + label.encode() + bytes(range(256)) * 4


# The real ZIPs deflate their media (and store a couple of members), so the
# fakes do the same: one media file per ZIP is stored uncompressed.
STORED_MEDIA = {
    "nhk16/media/20171206152741.mp3",
    "daijisen/media/s00033728.mp3",
    "shinmeikai8/media/00607.mp3",
}


def _write_media(zf: ZipFile, path: str, data: bytes) -> None:
    compress_type = ZIP_STORED if path in STORED_MEDIA else ZIP_DEFLATED
    zf.writestr(path, data, compress_type=compress_type)


def _nhk_entry(kana, kanji, accents, type_="headword", usage=None):
    return {
        "id": f"{kana}-{'-'.join(kanji)}-{type_}",
        "kana": kana,
        "kanji": kanji,
        "type": type_,
        "usage": usage,
        "class": None,
        "accents": [
            {
                "notStandardButPermissible": nonstandard,
                # pitch is an int, or a tuple for phrases with several
                # accent units (思う存分: オモウ [2] + ゾンブン [0])
                "accent": [
                    {
                        "pitchAccent": part,
                        "silencedMora": [],
                        "pronunciation": kana,
                        "notes": [],
                        "notStandardButPermissible": nonstandard,
                    }
                    for part in (pitch if isinstance(pitch, tuple) else (pitch,))
                ],
                "soundFile": sound_file,
            }
            for sound_file, pitch, nonstandard in accents
        ],
    }


NHK16_ENTRIES = [
    _nhk_entry("ひく", ["引く"], [("20171206152741.mp3", 0, False)]),
    # homophones: same kana, different kanji, different pitch
    _nhk_entry("はし", ["端"], [("20171115144006.mp3", 0, False)]),
    _nhk_entry("はし", ["箸"], [("20171115144013.mp3", 1, False)]),
    _nhk_entry("はし", ["橋"], [("20171115144019.mp3", 2, False)]),
    # kana-only loanword: empty kanji list
    _nhk_entry("コーヒー", [], [("20171115150000.mp3", 3, False)]),
    # two headwords for one (kana, kanji) pair with different pitch
    _nhk_entry("おぼん", ["お盆"], [("20171115151000.mp3", 2, False)], usage="〜に帰省する"),
    _nhk_entry("おぼん", ["お盆"], [("20171115151001.mp3", 0, False)], usage="〜で運ぶ"),
    # two headwords with the same pitch and sound file: not really ambiguous
    _nhk_entry("おしゃく", ["お酌"], [("20171115158000.mp3", 0, False)], usage="〜をする"),
    _nhk_entry("おしゃく", ["お酌"], [("20171115158000.mp3", 0, False)], usage="〜で飲む"),
    # one headword with two standard accents
    _nhk_entry(
        "おひらき",
        ["お開き"],
        [("20171115152000.mp3", 2, False), ("20171115152001.mp3", 0, False)],
    ),
    # a standard accent plus a not-standard-but-permissible one
    _nhk_entry(
        "せ", ["背"], [("20171115153000.mp3", 1, False), ("20171115153001.mp3", 0, True)]
    ),
    # non-headword entries carry no audio and no headword exists for them
    _nhk_entry("い", ["位"], [], type_="counter"),
    # a kana-only "reference" entry pointing at another spelling
    _nhk_entry("おゆうや", [], [], type_="reference"),
    # several kanji spellings stored as one comma-joined string
    _nhk_entry("これ", ["是，之，此"], [("20171115155000.mp3", 0, False)]),
    # kana-only entry; there is no 有難う spelling in NHK16
    _nhk_entry("ありがとう", [], [("20171115157000.mp3", 2, False)]),
    # ・ is part of the name, not a separator
    _nhk_entry("かんこく・ちょうせんご", ["韓国・朝鮮語"], [("20171115156000.mp3", 5, False)]),
    # a phrase with two accent units
    _nhk_entry("おもうぞんぶん", ["思う存分"], [("20171115159000.mp3", (2, 0), False)]),
    # dictionaries disagree on pitch: see DAIJISEN/SHINMEIKAI8 below
    _nhk_entry("なだれ", ["雪崩"], [("20171115160000.mp3", 0, False)]),
    _nhk_entry("あくび", ["欠伸"], [("20171115161000.mp3", 0, False)]),
    # 為 (ため, "for the sake of") [2]: contradicts shinmeikai8's only ため clip
    _nhk_entry("ため", ["為"], [("20171115162000.mp3", 2, False)]),
    # used by the real-data test for /utterances
    _nhk_entry("ひょうじ", ["表示"], [("20171115151714.mp3", 0, False)]),
]


def _f(kana_reading, pitch_number, pitch_pattern=""):
    return {
        "kana_reading": kana_reading,
        "pitch_pattern": pitch_pattern,
        "pitch_number": str(pitch_number),
    }


DAIJISEN_FILES = {
    "s00033728.ogg": _f("ひく", 0, "ひく○"),
    "s00005114.ogg": _f("はし", 1, "は↓し"),  # 箸
    "s00019151+s00019152.ogg": _f("はし", 2, "はし↓"),  # 橋
    "s00019151.ogg": _f("はし", 0, "はし○"),  # 端
    "s00004165.ogg": _f("たん", 1, "タ↓ン"),  # 端 (たん)
    "s00025435.ogg": _f("コーヒー", 3, "コーヒ↓ー"),
    "s00000500.ogg": _f("ありがとう", 2, "ありが↓とう"),
    "s00000600.ogg": _f("かき", 0, "かき○"),  # 柿
    "s00000601.ogg": _f("かき", "?", "?"),  # 牡蠣, pitch unknown
    "s00000700.ogg": _f("なだれ", 2, "なだ↓れ"),  # 雪崩: agrees with shinmeikai8
    "s00000701.ogg": _f("あくび", 1, "あ↓くび"),  # 欠伸: agrees with no one
}

DAIJISEN_HEADWORDS = {
    "引く": ["s00033728.ogg"],
    "箸": ["s00005114.ogg"],
    "橋": ["s00019151+s00019152.ogg"],
    "端": ["s00004165.ogg", "s00019151.ogg"],
    # the kana headword lists every homophone
    "はし": ["s00005114.ogg", "s00019151+s00019152.ogg", "s00019151.ogg"],
    "コーヒー": ["s00025435.ogg"],
    # only present under its kana headword
    "ありがとう": ["s00000500.ogg"],
    "かき": ["s00000600.ogg", "s00000601.ogg"],
    "牡蠣": ["s00000601.ogg"],
    "雪崩": ["s00000700.ogg"],
    "欠伸": ["s00000701.ogg"],
}

SHINMEIKAI8_FILES = {
    "00607.mp3": _f("ひく", 0, "ひく━"),
    "00575.mp3": _f("はし", 2, "はし＼"),  # 橋
    "01857.mp3": _f("はし", 1, "は＼し"),  # 箸
    "07564.mp3": _f("だいじ", 1, "だ＼いじ"),
    "07565.mp3": _f("だいじ", 0, "だいじ━"),
    "07566.mp3": _f("おおごと", 0, "おおごと━"),
    "08000.mp3": _f("おぼん", 2, "おぼ＼ん"),
    "09000.mp3": _f("なだれ", 2, "なだ＼れ"),
    "09001.mp3": _f("あくび", 0, "あくび━"),
    "00444.mp3": _f("ため", 0, "ため━"),  # 溜め ("reservoir")
}

SHINMEIKAI8_HEADWORDS = {
    "引く": ["00607.mp3"],
    "橋": ["00575.mp3"],
    "箸": ["01857.mp3"],
    "はし": ["00575.mp3", "01857.mp3"],
    "大事": ["07564.mp3", "07565.mp3", "07566.mp3"],
    "お盆": ["08000.mp3"],
    # kana headword whose clips (two pitches) all belong to one word: 大事
    "だいじ": ["07564.mp3", "07565.mp3"],
    "雪崩": ["09000.mp3"],
    "欠伸": ["09001.mp3"],
    # the kana headword ため holds only 溜め's clip: shinmeikai8 has no 為
    "溜め": ["00444.mp3"],
    "ため": ["00444.mp3"],
}


def _write_nhk16(path: Path) -> None:
    with ZipFile(path, "w") as zf:
        zf.writestr("nhk16/entries.json", json.dumps(NHK16_ENTRIES, ensure_ascii=False))
        sound_files = {
            accent["soundFile"] for entry in NHK16_ENTRIES for accent in entry["accents"]
        }
        for sound_file in sorted(sound_files):
            _write_media(zf, f"nhk16/media/{sound_file}", fake_mp3(sound_file))


def _write_index_json(path: Path, name: str, headwords: dict, files: dict) -> None:
    index_json = {
        "meta": {"name": name, "year": 2024, "version": 2, "media_dir": "media"},
        "headwords": headwords,
        "files": files,
    }
    with ZipFile(path, "w") as zf:
        zf.writestr(f"{name}/index.json", json.dumps(index_json, ensure_ascii=False))
        for ref in files:
            # media ships as .mp3 regardless of the ref's extension
            media_name = ref.rsplit(".", 1)[0] + ".mp3"
            _write_media(zf, f"{name}/media/{media_name}", fake_mp3(media_name))


def build_fake_dicts(directory: Path) -> Path:
    """Write fake nhk16, daijisen and shinmeikai8 ZIPs into ``directory``."""
    directory.mkdir(parents=True, exist_ok=True)
    _write_nhk16(directory / "nhk16.zip")
    _write_index_json(
        directory / "daijisen.zip", "daijisen", DAIJISEN_HEADWORDS, DAIJISEN_FILES
    )
    _write_index_json(
        directory / "shinmeikai8.zip",
        "shinmeikai8",
        SHINMEIKAI8_HEADWORDS,
        SHINMEIKAI8_FILES,
    )
    return directory
