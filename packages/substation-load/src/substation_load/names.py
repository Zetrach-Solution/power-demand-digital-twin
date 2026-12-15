"""Substation names as join keys.

The operators' capacity tables, the substation list, the line-flow labels and the metered series
spell the same substation differently: with or without the suffix that means "substation", with
full-width characters, with a numeric prefix, with a voltage annotation, with the small and voiced
variants of the kana "ke". Every table is joined on one normalized form of the name, the substation
key.

Japanese characters are written as \\u escapes (the repository's language rule); the comment beside
each pattern says what it matches. The strings are the same as the clean-room source's.
"""

from __future__ import annotations

import math
import re

# small ke, small tsu, the Kangxi radical "long", full-width A to F and 0 to 9 -> ke, tsu, the
# ideograph "long", ASCII
_FOLD = str.maketrans(
    "\u30f6\u30c3\u2fa7\uff21\uff22\uff23\uff24\uff25\uff26\uff10\uff11\uff12\uff13\uff14\uff15\uff16\uff17\uff18\uff19",
    "\u30b1\u30c4\u9577ABCDEF0123456789",
)


def substation_key(name) -> str:
    """The join key of a substation name; '' for a missing name."""
    if name is None or (isinstance(name, float) and math.isnan(name)):
        return ""
    s = str(name).translate(_FOLD)
    s = re.sub(r"[\s\u3000'\"]", "", s)  # white space, the ideographic space, quotes
    s = re.sub(r"^(\d+)", "", s)
    s = re.sub(r"\d+(?:\.\d+)?/\d+(?:\.\d+)?kV", "", s)  # voltage annotation "77/6kV"
    s = re.sub(r"(\u76f4\u914d|\u76f4\u6d41)$", "", s)  # "direct feed", "direct current"
    # "substation", "switching station", "switch pole", and the bracketed marks for a switching
    # station, a substation and a switch, in ASCII and in full-width brackets
    s = re.sub(
        r"(\u5909\u96fb\u6240|\u958b\u9589\u6240|\u958b\u9589\u5668\u67f1|\(\u958bB\)"
        r"|\uff08\u958bB\uff09|\(\u5909\)|\uff08\u5909\uff09|\(\u958b\)|\uff08\u958b\uff09)",
        "",
        s,
    )
    # a bracketed part that names a substation replaces the name
    m = re.search(r"[\uff08(]([^\uff08()\uff09]*\u5909\u96fb\u6240[^\uff08()\uff09]*)[)\uff09]", s)
    if m:
        s = m.group(1)
    # trailing "substation", "distribution tower", "converter station", "SS"
    s = re.sub(r"(\u5909\u96fb\u6240|\u914d\u96fb\u5854|\u5909\u63db\u6240|SS)$", "", s)
    s = s.replace("\u304c", "\u30b1").replace("\u30f6", "\u30b1").replace("\u30ac", "\u30b1")
    s = re.sub(r"(\u5c40\u914d|\u4e2d\u9593)$", "", s)  # trailing "station feed", "intermediate"
    s = re.sub(r"\u5c40$", "", s)  # trailing "station"
    s = re.sub(r"\u5909$", "", s)  # trailing short form of "substation"
    return re.sub(r"\u914d\u5909\d*\u53f7?$", "", s)  # trailing "distribution substation No. n"


# separators (middle dots, commas, the ideographic comma), digits (ASCII and full-width), and the
# circuit letters ("L", full-width "L", the counter "No.")
_SEP, _DIG, _LET = "\u30fb\uff65,\uff0c\u3001", "0-9\uff10-\uff19", "Ll\uff2c\u53f7"
# fmt: off
_CIRCUIT_NUMBERS = re.compile(
    r"(?:"
    r"[" + _DIG + r"]+(?:[" + _SEP + r"][" + _DIG + r"]+)*\s*[" + _LET + r"]"
    r"|"
    r"[" + _DIG + r"]+\s*[" + _LET + r"](?:\s*[" + _SEP + r"]\s*[" + _DIG + r"]+\s*[" + _LET + r"])+"
    r")\s*$")
# fmt: on


def circuit_key(name) -> str:
    """A circuit's identity with its trailing circuit numbers removed.

    The operator writes a double circuit as '<line name>1/2L' with a middle dot between the numbers,
    a reading of the drawing as '<line name>1L,2L'; both reduce to the same key.
    """
    s = str(name).replace("\uff65", "\u30fb")  # half-width middle dot -> middle dot
    return substation_key(_CIRCUIT_NUMBERS.sub("", s).strip())
