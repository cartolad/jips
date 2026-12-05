"""Integration tests against the real dictionaries in dicts/.

These are skipped when the ZIPs are absent (e.g. in CI); the same behaviour is
covered against fake dictionaries in test_audioserver.py.
"""

import pytest
from jsonschema import validate

from jips.audioserver import dicts

from .conftest import requires_real_dicts

pytestmark = [requires_real_dicts, pytest.mark.real_dicts]


def test_dicts_loaded():
    assert {"nhk16", "shinmeikai8", "daijisen"}.issubset(dicts.keys())


def test_stats(client):
    resp = client.get("/stats")
    assert resp.status_code == 200
    assert {"nhk16", "shinmeikai8", "daijisen"}.issubset(resp.json.keys())
    for stats in resp.json.values():
        assert isinstance(stats["words"], int)
        assert isinstance(stats["sounds"], int)


def test_audio__success(client, audiojson_schema):
    """Test that audio is found correctly when present"""
    term = "引く"
    reading = "ひく"
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert resp.status_code == 200
    validate(instance=resp.json, schema=audiojson_schema)

    expected = {
        "type": "audioSourceList",
        "audioSources": [
            {
                "name": "[daijisen] 引く ひく￣ [0]",
                "url": "http://localhost/utterances/daijisen/s00033728.mp3",
            },
            {
                "name": "[nhk16] 引く ひく￣ [0]",
                "url": "http://localhost/utterances/nhk16/20171206152741.mp3",
            },
            {
                "name": "[shinmeikai8] 引く ひく￣ [0]",
                "url": "http://localhost/utterances/shinmeikai8/00607.mp3",
            },
        ],
    }
    assert sorted(resp.json["audioSources"], key=lambda s: s["name"]) == sorted(
        expected["audioSources"], key=lambda s: s["name"]
    )

    url = sorted(resp.json["audioSources"], key=lambda s: s["name"])[0]["url"]
    assert url.startswith("http://localhost")

    mp3_resp = client.get(url)
    assert mp3_resp.status_code == 200
    assert mp3_resp.data[:3] == b"ID3", "doesn't look like an mp3 file!"


def test_audiojson__source_ordering_prefers_high_tiers(client):
    term = "引く"
    reading = "ひく"
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert resp.status_code == 200

    source_names = [s["name"] for s in resp.json["audioSources"]]
    # shinmeikai8 is tier 2: when nhk16 or daijisen also answer, every tier-1
    # source must come before the shinmeikai8 source
    tier2_idx = next(i for i, n in enumerate(source_names) if n.startswith("[shinmeikai8]"))
    tier1_idxs = [
        i for i, n in enumerate(source_names) if n.startswith("[nhk16]") or n.startswith("[daijisen]")
    ]
    assert tier1_idxs
    assert all(i < tier2_idx for i in tier1_idxs), "shinmeikai8 must be ordered after tier-1 sources"

    # ordering is deterministic for a given term/reading
    again = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert source_names == [s["name"] for s in again.json["audioSources"]]


def test_audiojson__shinmeikai8(client, audiojson_schema):
    term = "引く"
    reading = "ひく"
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert resp.status_code == 200
    validate(instance=resp.json, schema=audiojson_schema)

    sources = [s for s in resp.json["audioSources"] if s["name"].startswith("[shinmeikai8] 引く")]
    assert len(sources) == 1
    assert sources[0]["url"].endswith("/utterances/shinmeikai8/00607.mp3")

    mp3_resp = client.get(sources[0]["url"])
    assert mp3_resp.status_code == 200
    assert mp3_resp.data[:3] == b"ID3", "doesn't look like an mp3 file!"


def test_audiojson__daijisen(client, audiojson_schema):
    term = "引く"
    reading = "ひく"
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert resp.status_code == 200
    validate(instance=resp.json, schema=audiojson_schema)

    sources = [s for s in resp.json["audioSources"] if s["name"].startswith("[daijisen] 引く")]
    assert len(sources) == 1
    assert sources[0]["url"].endswith("/utterances/daijisen/s00033728.mp3")

    mp3_resp = client.get(sources[0]["url"])
    assert mp3_resp.status_code == 200
    assert mp3_resp.data[:3] == b"ID3", "doesn't look like an mp3 file!"


def test_audiojson__daijisen_reading_disambiguation(client, audiojson_schema):
    """A headword shared by several readings must only return the requested
    reading's audio: 角 has かく / かど / すみ."""
    resp = client.get("/audio.json", query_string={"term": "角", "reading": "かど"})
    assert resp.status_code == 200
    validate(instance=resp.json, schema=audiojson_schema)

    urls = [s["url"] for s in resp.json["audioSources"] if s["name"].startswith("[daijisen] 角")]
    assert urls == ["http://localhost/utterances/daijisen/s00000859.mp3"]


def test_audiojson__daijisen_excludes_other_readings(client):
    """生/なま must not return the せい / しょう / うぶ audio sharing the 生 headword."""
    resp = client.get("/audio.json", query_string={"term": "生", "reading": "なま"})
    assert resp.status_code == 200

    urls = [s["url"] for s in resp.json["audioSources"] if s["name"].startswith("[daijisen] 生")]
    assert urls == ["http://localhost/utterances/daijisen/s00031998.mp3"]


def test_audiojson__shinmeikai8_reading_disambiguation(client):
    """大事/だいじ must not return the おおごと audio."""
    resp = client.get("/audio.json", query_string={"term": "大事", "reading": "だいじ"})
    assert resp.status_code == 200

    urls = [
        s["url"] for s in resp.json["audioSources"] if s["name"].startswith("[shinmeikai8] 大事")
    ]
    assert sorted(urls) == [
        "http://localhost/utterances/shinmeikai8/07564.mp3",
        "http://localhost/utterances/shinmeikai8/07565.mp3",
    ]


def test_audio__daijisen_combined_url(client):
    """部/ぶ's only daijisen clip is a joined "+" clip (two recordings with a
    pause between): not offered, but still served, since existing Anki cards
    and caches may link to it."""
    resp = client.get("/audio.json?term=%E9%83%A8&reading=%E3%81%B6")
    assert not [s for s in resp.json["audioSources"] if "+" in s["url"]]

    mp3_resp = client.get("/utterances/daijisen/s00005446+s00019366.mp3")
    assert mp3_resp.status_code == 200
    assert mp3_resp.data[:3] == b"ID3", "doesn't look like an mp3 file!"


def test_audio__repeat(client, audiojson_schema):
    term = "引く"
    reading = "ひく"
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert resp.status_code == 200
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert resp.status_code == 200


def test_audio__headword_and_counter(client, audiojson_schema):
    resp = client.get("/audio.json?term=%E9%83%A8&reading=%E3%81%B6")
    assert resp.status_code == 200
    validate(instance=resp.json, schema=audiojson_schema)


def test_audiojson__ambiguous_dict_does_not_break_response(client, audiojson_schema):
    # alternate examples:
    # /audio.json?term=%E6%9C%AC%E9%A4%A8&reading=%E3%81%BB%E3%82%93%E3%81%8B%E3%82%93
    # /audio.json?term=%E6%9E%9A&reading=%E3%81%BE%E3%81%84
    # /audio.json?term=%E4%BD%95%E5%9B%9E&reading=%E3%81%AA%E3%82%93%E3%81%8B%E3%81%84
    # NHK16 has several headwords with different pitch for this term; the
    # other dictionaries still answer, so the endpoint must not 500.
    resp = client.get(
        "/audio.json?term=%E5%A4%A7%E4%BA%8B&reading=%E3%81%A0%E3%81%84%E3%81%98"
    )
    assert resp.status_code == 200
    validate(instance=resp.json, schema=audiojson_schema)
    assert len(resp.json["audioSources"]) > 0


def test_audio(client):
    resp = client.get("/utterances/nhk16/20171115151714.mp3")
    assert resp.status_code == 200

    # check content type is correct
    assert resp.headers["Content-Type"] == "audio/mpeg"

    # check cache headers are there
    assert "Expires" in resp.headers
    assert "public" in resp.headers["Cache-Control"]



@pytest.mark.parametrize(
    "term, reading", [("テレビ", "テレビ"), ("ありがとう", "ありがとう"), ("コーヒー", "コーヒー")]
)
def test_nhk16__kana_only_words(client, term, reading):
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert any(s["name"].startswith("[nhk16]") for s in resp.json["audioSources"])


@pytest.mark.parametrize("term", ["係", "掛"])
def test_nhk16__comma_joined_kanji(client, term):
    resp = client.get("/audio.json", query_string={"term": term, "reading": "かかり"})
    assert any(s["name"].startswith("[nhk16]") for s in resp.json["audioSources"])


@pytest.mark.parametrize("term, reading", [("位", "い"), ("型", "がた"), ("あったかい", "あったかい")])
def test_nhk16__non_headword_entries_do_not_500(client, term, reading):
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    assert resp.status_code == 200


def test_nhk16__pitch_by_meaning_sorted_last(client):
    """あした's NHK pitch depends on meaning; those clips come last, labelled."""
    resp = client.get("/audio.json", query_string={"term": "あした", "reading": "あした"})
    names = [s["name"] for s in resp.json["audioSources"]]
    nhk = [i for i, n in enumerate(names) if n.startswith("[nhk16]")]
    assert len(nhk) >= 2
    assert nhk == list(range(len(names) - len(nhk), len(names)))
    assert all("〜" in names[i] for i in nhk)


@pytest.mark.parametrize("term, reading", [("はし", "はし"), ("あめ", "あめ"), ("かき", "かき")])
def test_indexjson__kana_homophones_not_guessed(client, term, reading):
    """Kana headwords list every homophone's clips with different pitches."""
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    names = [s["name"] for s in resp.json["audioSources"]]
    assert not any(n.startswith(("[daijisen]", "[shinmeikai8]")) for n in names)


@pytest.mark.parametrize(
    "term, reading, daijisen",
    [("雨", "あめ", "s00013366"), ("飴", "あめ", "s00013365"), ("箸", "はし", "s00005114")],
)
def test_indexjson__kanji_homophones_get_their_own_clip(client, term, reading, daijisen):
    resp = client.get("/audio.json", query_string={"term": term, "reading": reading})
    urls = [s["url"] for s in resp.json["audioSources"] if s["name"].startswith("[daijisen]")]
    assert urls == [f"http://localhost/utterances/daijisen/{daijisen}.mp3"]


@pytest.mark.parametrize("term", ["ため", "けんか"])
def test_kana_headword_clip_of_another_word_not_offered(client, term):
    """shinmeikai8's kana ため holds only 溜め [0]; 為 is [2]. けんか: 喧嘩 [0] vs
    献花 [1]. The kana term could mean either, so no index.json clip."""
    resp = client.get("/audio.json", query_string={"term": term, "reading": term})
    names = [s["name"] for s in resp.json["audioSources"]]
    assert not any(n.startswith(("[daijisen]", "[shinmeikai8]")) for n in names)


@pytest.mark.parametrize("term", ["あそこ", "もちろん", "それ"])
def test_kana_words_still_answered(client, term):
    resp = client.get("/audio.json", query_string={"term": term, "reading": term})
    assert resp.json["audioSources"]
