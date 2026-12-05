"""Render pitch accent numbers as a visual pattern on the reading.

A pitch accent number is the mora after which the pitch drops: は＼し [1],
はし＼ [2] (the drop shows on a following particle), and [0] never drops:
はし￣.
"""

# Small kana that join the preceding kana into one mora (きょ, ティ).
# っ/ッ, ん/ン and ー are morae in their own right.
_SMALL_KANA = set("ぁぃぅぇぉゃゅょゎァィゥェォャュョヮ")

DOWNSTEP = "＼"
FLAT = "￣"


def _is_kana(ch: str) -> bool:
    # ・ is in the katakana block but joins the parts of a compound name
    return "ぁ" <= ch <= "ヿ" and ch != "・"


def morae(reading: str) -> list[str]:
    result: list[str] = []
    for ch in reading:
        if ch in _SMALL_KANA and result:
            result[-1] += ch
        else:
            result.append(ch)
    return result


def _single_pattern(mora: list[str], number: int) -> str | None:
    if number == 0:
        return "".join(mora) + FLAT
    if number > len(mora):
        return None
    return "".join(mora[:number]) + DOWNSTEP + "".join(mora[number:])


def pitch_pattern(reading: str, pitch: str | None) -> str | None:
    """The reading with its downstep marked, e.g. ("はし", "1") -> "は＼し".

    ``pitch`` is a pitch label as on Utterance: "0", alternatives "1,0" (each
    rendered, joined by "・"), or a multi-unit phrase "2+0" (not rendered:
    the unit boundaries aren't known). None when it can't be rendered.
    """
    if pitch is None or "+" in pitch or not reading or not all(map(_is_kana, reading)):
        return None
    mora = morae(reading)
    patterns = []
    for number in pitch.split(","):
        if not number.isdigit():
            return None
        pattern = _single_pattern(mora, int(number))
        if pattern is None:
            return None
        patterns.append(pattern)
    return "・".join(patterns)
