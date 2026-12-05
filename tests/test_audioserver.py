"""Tests against the fake dictionaries in fakedicts.py (these run in CI)."""

from zipfile import ZipFile

import pytest
from jsonschema import validate

from .conftest import random_string


def get_sources(client, term, reading, schema=None):
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert resp.status_code == 200
    if schema is not None:
        validate(instance=resp.json, schema=schema)
    return resp.json["audioSources"]


def urls_from(sources, dict_name):
    return sorted(
        s["url"].removeprefix("http://localhost")
        for s in sources
        if s["name"].startswith(f"[{dict_name}]")
    )


# --- basic endpoints --------------------------------------------------------


def test_ok(client):
    resp = client.get("/ok")
    assert resp.status_code == 200
    assert resp.json == {"ok": True}


def test_index(client):
    resp = client.get("/")
    assert resp.status_code == 200


def test_dicts_loaded(fake_dicts):
    assert set(fake_dicts) == {"nhk16", "shinmeikai8", "daijisen"}


def test_stats(client):
    resp = client.get("/stats")
    assert resp.status_code == 200
    assert set(resp.json) == {"nhk16", "shinmeikai8", "daijisen"}
    for stats in resp.json.values():
        assert isinstance(stats["words"], int) and stats["words"] > 0
        assert isinstance(stats["sounds"], int) and stats["sounds"] > 0


def test_stats__nhk16_counts_kana_only_words(client):
    """Words are distinct (reading, spelling) pairs among headwords with audio;
    a kana-only word counts once under its kana."""
    from .fakedicts import NHK16_ENTRIES

    expected = {
        (e["kana"], spelling)
        for e in NHK16_ENTRIES
        if e["type"] == "headword" and e["accents"]
        for kanji in (e["kanji"] or [e["kana"]])
        for spelling in kanji.split("，")
    }
    assert client.get("/stats").json["nhk16"]["words"] == len(expected)


def test_audiojson__invalid_request(client):
    resp = client.get("/audio.json")
    assert resp.status_code == 400


def test_audiojson__noaudio(client, audiojson_schema):
    sources = get_sources(client, random_string(), random_string(), audiojson_schema)
    assert sources == []


def test_audio_invalid_id(client):
    resp = client.get("/utterances/nhk16/ date .mp3")
    assert resp.status_code == 400


# --- a simple word found in all dictionaries --------------------------------


def test_audiojson__all_dicts(client, audiojson_schema):
    sources = get_sources(client, "引く", "ひく", audiojson_schema)
    assert sorted(s["name"] for s in sources) == [
        "[daijisen] 引く ひく￣ [0]",
        "[nhk16] 引く ひく￣ [0]",
        "[shinmeikai8] 引く ひく￣ [0]",
    ]
    assert urls_from(sources, "nhk16") == ["/utterances/nhk16/20171206152741.mp3"]
    # daijisen refs say .ogg but the media shipped is .mp3
    assert urls_from(sources, "daijisen") == ["/utterances/daijisen/s00033728.mp3"]
    assert urls_from(sources, "shinmeikai8") == ["/utterances/shinmeikai8/00607.mp3"]


@pytest.mark.parametrize(
    "url",
    [
        "/utterances/nhk16/20171206152741.mp3",
        "/utterances/daijisen/s00033728.mp3",
        "/utterances/daijisen/s00019151+s00019152.mp3",
        "/utterances/shinmeikai8/00607.mp3",
    ],
)
def test_utterance_file(client, url):
    resp = client.get(url)
    assert resp.status_code == 200
    assert resp.data[:3] == b"ID3"
    assert resp.headers["Content-Type"] == "audio/mpeg"
    assert "Expires" in resp.headers
    assert "public" in resp.headers["Cache-Control"]


def test_utterance_file__bytes_match_zip(client, fake_dicts):
    """Every clip served is byte-identical to the ZIP member, whether it is
    deflated or stored."""
    checked = 0
    for name, dict_client in fake_dicts.items():
        with ZipFile(dict_client.zipfile_path) as zf:
            for member in zf.namelist():
                prefix = f"{name}/media/"
                if not member.startswith(prefix):
                    continue
                stem, ext = member.removeprefix(prefix).rsplit(".", 1)
                resp = client.get(f"/utterances/{name}/{stem}.{ext}")
                assert resp.status_code == 200, member
                assert resp.data == zf.read(member), member
                checked += 1
    assert checked > 20


def test_audiojson__tier_ordering(client):
    names = [s["name"] for s in get_sources(client, "引く", "ひく")]
    # shinmeikai8 (tier 2) must come after every tier-1 source
    assert names[-1].startswith("[shinmeikai8]")
    # and the order is deterministic for a given lookup
    assert names == [s["name"] for s in get_sources(client, "引く", "ひく")]


# --- homophones: same reading, different word, different pitch ---------------


@pytest.mark.parametrize(
    "term, nhk, daijisen, shinmeikai8",
    [
        (
            "橋",
            ["/utterances/nhk16/20171115144019.mp3"],
            [],  # daijisen's only 橋 clip is a joined "+" clip: not offered
            ["/utterances/shinmeikai8/00575.mp3"],
        ),
        (
            "箸",
            ["/utterances/nhk16/20171115144013.mp3"],
            ["/utterances/daijisen/s00005114.mp3"],
            ["/utterances/shinmeikai8/01857.mp3"],
        ),
    ],
)
def test_audiojson__homophones_not_mixed(client, term, nhk, daijisen, shinmeikai8):
    sources = get_sources(client, term, "はし")
    assert urls_from(sources, "nhk16") == nhk
    assert urls_from(sources, "daijisen") == daijisen
    assert urls_from(sources, "shinmeikai8") == shinmeikai8


def test_audiojson__reading_disambiguation(client):
    """端 is listed with はし and たん clips; はし must not get the たん audio."""
    sources = get_sources(client, "端", "はし")
    assert urls_from(sources, "daijisen") == ["/utterances/daijisen/s00019151.mp3"]


def test_audiojson__reading_disambiguation_shinmeikai8(client):
    """大事/だいじ must not return the おおごと audio."""
    sources = get_sources(client, "大事", "だいじ")
    assert urls_from(sources, "shinmeikai8") == [
        "/utterances/shinmeikai8/07564.mp3",
        "/utterances/shinmeikai8/07565.mp3",
    ]


# --- kana-only words ----------------------------------------------------------


def test_audiojson__kana_only_word_indexjson(client):
    """Yomitan sends term == reading for kana-only words."""
    sources = get_sources(client, "コーヒー", "コーヒー")
    assert urls_from(sources, "daijisen") == ["/utterances/daijisen/s00025435.mp3"]


def test_audiojson__kanji_term_falls_back_to_kana_headword(client):
    """有難う is only present under the headword ありがとう."""
    sources = get_sources(client, "有難う", "ありがとう")
    assert urls_from(sources, "daijisen") == ["/utterances/daijisen/s00000500.mp3"]


# --- NHK16 specifics ----------------------------------------------------------


def test_nhk16__multiple_accents_all_returned(client):
    sources = get_sources(client, "お開き", "おひらき")
    assert urls_from(sources, "nhk16") == [
        "/utterances/nhk16/20171115152000.mp3",
        "/utterances/nhk16/20171115152001.mp3",
    ]


def test_nhk16__nonstandard_accent_skipped(client):
    sources = get_sources(client, "背", "せ")
    assert urls_from(sources, "nhk16") == ["/utterances/nhk16/20171115153000.mp3"]


def test_nhk16__same_pitch_headwords_not_ambiguous(client):
    """お酌 has two NHK headwords sharing one pitch and sound file: return it
    once, like any other word (JAP-42)."""
    sources = get_sources(client, "お酌", "おしゃく")
    assert urls_from(sources, "nhk16") == ["/utterances/nhk16/20171115158000.mp3"]
    nhk_names = [s["name"] for s in sources if s["name"].startswith("[nhk16]")]
    assert "〜" not in nhk_names[0]


def test_nhk16__different_pitch_headwords_labelled_and_last(client, audiojson_schema):
    """お盆 has two NHK headwords whose pitch differs by meaning. Both are
    returned, labelled with NHK's usage example, and placed after every other
    source so Yomitan doesn't auto-play a guess (JAP-42)."""
    sources = get_sources(client, "お盆", "おぼん", audiojson_schema)
    assert urls_from(sources, "nhk16") == [
        "/utterances/nhk16/20171115151000.mp3",
        "/utterances/nhk16/20171115151001.mp3",
    ]
    names = [s["name"] for s in sources]
    assert names[0].startswith("[shinmeikai8]")
    nhk_names = names[1:]
    assert all(n.startswith("[nhk16]") for n in nhk_names)
    assert any("〜に帰省する" in n for n in nhk_names)
    assert any("〜で運ぶ" in n for n in nhk_names)


def test_nhk16__kana_only_word(client):
    """NHK16 kana-only entries have an empty kanji list; Yomitan sends
    term == reading for them (JAP-36)."""
    sources = get_sources(client, "コーヒー", "コーヒー")
    assert urls_from(sources, "nhk16") == ["/utterances/nhk16/20171115150000.mp3"]


def test_nhk16__kana_query_does_not_match_kanji_homophones(client):
    """はし written in kana could be 橋, 箸 or 端 (three pitches): NHK has no
    kana-only はし entry, so it must not guess."""
    sources = get_sources(client, "はし", "はし")
    assert urls_from(sources, "nhk16") == []


def test_nhk16__kanji_term_does_not_match_kana_only_entry(client):
    """A kanji term is only matched against entries listing that kanji, even
    when NHK has a kana-only entry with the same reading."""
    sources = get_sources(client, "有難う", "ありがとう")
    assert urls_from(sources, "nhk16") == []


@pytest.mark.parametrize("term", ["是", "之", "此"])
def test_nhk16__comma_joined_kanji(client, term):
    """NHK16 sometimes stores alternative spellings as one "是，之，此" string
    (JAP-38)."""
    sources = get_sources(client, term, "これ")
    assert urls_from(sources, "nhk16") == ["/utterances/nhk16/20171115155000.mp3"]


def test_nhk16__middle_dot_kanji_not_split(client):
    """・ joins parts of one name (韓国・朝鮮語), so it is not a separator."""
    assert urls_from(get_sources(client, "韓国", "かんこく・ちょうせんご"), "nhk16") == []
    sources = get_sources(client, "韓国・朝鮮語", "かんこく・ちょうせんご")
    assert urls_from(sources, "nhk16") == ["/utterances/nhk16/20171115156000.mp3"]


@pytest.mark.parametrize("term, reading", [("位", "い"), ("おゆうや", "おゆうや")])
def test_nhk16__non_headword_entries_do_not_500(client, term, reading):
    """Counter and reference entries have no audio; when only they match, NHK16
    returns nothing instead of crashing the whole response (JAP-37)."""
    assert urls_from(get_sources(client, term, reading), "nhk16") == []


# --- homophones under kana headwords (JAP-35) --------------------------------


@pytest.mark.parametrize("dict_name", ["daijisen", "shinmeikai8"])
def test_indexjson__fallback_does_not_mix_homophones(client, dict_name):
    """筯 (a variant spelling) is not a headword, so the lookup falls back to the
    kana headword はし - which holds 橋, 箸 and 端 with different pitches. We
    can't know which word is meant, so nothing is returned."""
    assert urls_from(get_sources(client, "筯", "はし"), dict_name) == []


@pytest.mark.parametrize("dict_name", ["daijisen", "shinmeikai8"])
def test_indexjson__kana_term_homophones_not_guessed(client, dict_name):
    """はし written in kana is equally ambiguous."""
    assert urls_from(get_sources(client, "はし", "はし"), dict_name) == []


def test_indexjson__kana_headword_with_one_pitch_still_used(client):
    """ありがとう has a single pitch under its kana headword, so both the
    kana term and the 有難う fallback can safely use it."""
    for term in ("ありがとう", "有難う"):
        sources = get_sources(client, term, "ありがとう")
        assert urls_from(sources, "daijisen") == ["/utterances/daijisen/s00000500.mp3"]


def test_indexjson__kanji_headword_with_several_pitches_kept(client):
    """Several pitches under one kanji spelling are variants of the same word
    (大事 だいじ [1] and [0]), so they are all returned."""
    sources = get_sources(client, "大事", "だいじ")
    assert len(urls_from(sources, "shinmeikai8")) == 2


def test_indexjson__kana_headword_for_one_word_kept(client):
    """The kana headword だいじ has two pitches, but both clips are 大事's
    (variants of one word), so they are safe to return."""
    sources = get_sources(client, "だいじ", "だいじ")
    assert urls_from(sources, "shinmeikai8") == [
        "/utterances/shinmeikai8/07564.mp3",
        "/utterances/shinmeikai8/07565.mp3",
    ]


def test_indexjson__kana_headword_clip_contradicted_by_other_dict(client):
    """shinmeikai8's kana headword ため holds a single clip, 溜め's [0]. It
    agrees with itself, but NHK16 knows 為 (ため) is [2]: the kana term could
    mean either word, so the 溜め clip must not be offered for ため."""
    assert urls_from(get_sources(client, "ため", "ため"), "shinmeikai8") == []


def test_indexjson__kana_headword_clip_uncontradicted_kept(client):
    """だいじ's clips belong to 大事 and no dictionary knows another word
    read だいじ with a different pitch, so they stay."""
    assert len(urls_from(get_sources(client, "だいじ", "だいじ"), "shinmeikai8")) == 2


def test_indexjson__unknown_pitch_counts_as_different(client):
    """daijisen marks some pitches "?"; a kana headword mixing "?" with a
    known pitch is not trusted."""
    assert urls_from(get_sources(client, "かき", "かき"), "daijisen") == []


# --- pitch labels and ordering (JAP-41) ---------------------------------------


def names_from(sources, dict_name):
    return [s["name"] for s in sources if s["name"].startswith(f"[{dict_name}]")]


def test_pitch__shown_in_names(client):
    sources = get_sources(client, "箸", "はし")
    assert sorted(s["name"] for s in sources) == [
        "[daijisen] 箸 は＼し [1]",
        "[nhk16] 箸 は＼し [1]",
        "[shinmeikai8] 箸 は＼し [1]",
    ]


def test_pitch__unknown_has_no_label(client):
    assert names_from(get_sources(client, "牡蠣", "かき"), "daijisen") == ["[daijisen] 牡蠣"]


def test_pitch__nhk_phrase_with_two_accent_units(client):
    sources = get_sources(client, "思う存分", "おもうぞんぶん")
    assert names_from(sources, "nhk16") == ["[nhk16] 思う存分 [2+0]"]


def test_pitch__label_comes_before_usage_note(client):
    names = names_from(get_sources(client, "お盆", "おぼん"), "nhk16")
    assert sorted(names) == [
        "[nhk16] お盆 おぼん￣ [0] (〜で運ぶ)",
        "[nhk16] お盆 おぼ＼ん [2] (〜に帰省する)",
    ]


@pytest.mark.parametrize(
    "term, reading, first",
    [
        # nhk16 says [0]; daijisen and shinmeikai8 say [2]
        ("雪崩", "なだれ", "[daijisen] 雪崩 なだ＼れ [2]"),
        # daijisen says [1]; nhk16 and shinmeikai8 say [0]
        ("欠伸", "あくび", "[nhk16] 欠伸 あくび￣ [0]"),
    ],
)
def test_pitch__majority_plays_first(client, term, reading, first):
    """When dictionaries disagree, the clip whose pitch most other dictionaries
    share comes first (Yomitan auto-plays it), tiers permitting."""
    names = [s["name"] for s in get_sources(client, term, reading)]
    assert names[0] == first
    assert names[-1].startswith("[shinmeikai8]")


# --- /utterances errors (JAP-39, JAP-40) -------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "/utterances/nosuchdict/00001.mp3",  # unknown dict
        "/utterances/nhk16/20171206152741.wav",  # unknown extension
        "/utterances/nhk16/99999999999999.mp3",  # no such NHK16 clip
        "/utterances/daijisen/s99999999.mp3",  # no such index.json clip
    ],
)
def test_utterance_file__not_found(client, url):
    assert client.get(url).status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "/utterances/nhk16/2017*.mp3",  # unzip would treat * as a wildcard
        "/utterances/nhk16/20171206152741abc.mp3",
        "/utterances/daijisen/s0003372%3F.mp3",  # ? (encoded)
    ],
)
def test_utterance_file__invalid_id(client, url):
    assert client.get(url).status_code == 400


def test_index__lookup_shows_playable_clips(client):
    resp = client.get("/", query_string={"term": "箸", "reading": "はし"})
    assert resp.status_code == 200
    page = resp.get_data(as_text=True)
    assert "は＼し" in page
    assert page.count("<audio") == len(get_sources(client, "箸", "はし"))
    assert "/utterances/" in page


def test_index__kana_term_reading_defaults_to_term(client):
    page = client.get("/", query_string={"term": "コーヒー"}).get_data(as_text=True)
    assert "コーヒ＼ー" in page


def test_index__no_audio_explains_why(client):
    page = client.get("/", query_string={"term": "はし"}).get_data(as_text=True)
    assert "<audio" not in page and "won't guess" in page


def test_index__stylesheet_is_served_locally(client):
    page = client.get("/").get_data(as_text=True)
    assert "/static/pico/pico.min.css" in page and "https://" not in page.split("<body")[0]
    css = client.get("/static/pico/pico.min.css")
    assert css.status_code == 200 and b"Pico CSS" in css.data


def test_daijisen__joined_clips_not_offered(client):
    """Daijisen "+" refs are two recordings joined by about a second of
    silence: the word said twice, or another word after it. Never wanted, so
    they aren't offered."""
    for term in ("橋", "はし"):
        assert not [u for u in urls_from(get_sources(client, term, "はし"), "daijisen") if "+" in u]


def test_daijisen__joined_clip_still_counts_for_homophones(client):
    """Dropping 橋's joined clip [2] must not make kana はし look like it has
    one pitch: daijisen still refuses the homophones."""
    assert urls_from(get_sources(client, "はし", "はし"), "daijisen") == []
