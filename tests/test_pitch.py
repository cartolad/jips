import pytest

from jips.pitch import morae, pitch_pattern


@pytest.mark.parametrize(
    "reading, expected",
    [
        ("はし", ["は", "し"]),
        ("きょう", ["きょ", "う"]),  # small ょ joins the mora before it
        ("がっこう", ["が", "っ", "こ", "う"]),  # っ is its own mora
        ("しんぶん", ["し", "ん", "ぶ", "ん"]),  # so is ん
        ("コーヒー", ["コ", "ー", "ヒ", "ー"]),  # and ー
        ("ティーシャツ", ["ティ", "ー", "シャ", "ツ"]),
        ("オフかい", ["オ", "フ", "か", "い"]),
    ],
)
def test_morae(reading, expected):
    assert morae(reading) == expected


@pytest.mark.parametrize(
    "reading, pitch, expected",
    [
        ("はし", "0", "はし￣"),  # heiban: never drops (端)
        ("はし", "1", "は＼し"),  # atamadaka: drops after the 1st mora (箸)
        ("はし", "2", "はし＼"),  # odaka: drops after the last mora (橋)
        ("きょう", "1", "きょ＼う"),
        ("コーヒー", "3", "コーヒ＼ー"),
        ("がっこう", "0", "がっこう￣"),
        ("はし", "1,0", "は＼し・はし￣"),  # alternatives
        ("はし", "3", None),  # drop beyond the last mora: data error
        ("おもうぞんぶん", "2+0", None),  # multi-unit phrase
        ("はし", None, None),  # unknown
        ("はし", "?", None),
        ("2DK", "1", None),  # not kana
        ("かんこく・ちょうせんご", "5", None),  # ・ joins a compound name
    ],
)
def test_pitch_pattern(reading, pitch, expected):
    assert pitch_pattern(reading, pitch) == expected
