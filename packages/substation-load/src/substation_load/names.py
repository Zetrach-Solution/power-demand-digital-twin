"""Substation names as join keys.

The operators' capacity tables, the substation list, the line-flow labels and the metered series
spell the same substation differently: with or without the suffix 変電所, with full-width
characters, with a numeric prefix, with a voltage annotation, with ヶ/ケ/が/ガ variants. Every
table is joined on one normalized form of the name, the substation key.
"""
from __future__ import annotations

import math
import re

_FOLD = str.maketrans("ヶッ⾧ＡＢＣＤＥＦ０１２３４５６７８９", "ケツ長ABCDEF0123456789")


def substation_key(name) -> str:
    """The join key of a substation name; '' for a missing name."""
    if name is None or (isinstance(name, float) and math.isnan(name)):
        return ""
    s = str(name).translate(_FOLD)
    s = re.sub(r"[\s　'\"]", "", s)
    s = re.sub(r"^(\d+)", "", s)
    s = re.sub(r"\d+(?:\.\d+)?/\d+(?:\.\d+)?kV", "", s)          # voltage annotation "77/6kV"
    s = re.sub(r"(直配|直流)$", "", s)
    s = re.sub(r"(変電所|開閉所|開閉器柱|\(開B\)|（開B）|\(変\)|（変）|\(開\)|（開）)", "", s)
    m = re.search(r"[（(]([^（()）]*変電所[^（()）]*)[)）]", s)
    if m:
        s = m.group(1)
    s = re.sub(r"(変電所|配電塔|変換所|SS)$", "", s)
    s = s.replace("が", "ケ").replace("ヶ", "ケ").replace("ガ", "ケ")
    s = re.sub(r"(局配|中間)$", "", s)
    s = re.sub(r"局$", "", s)
    s = re.sub(r"変$", "", s)
    return re.sub(r"配変\d*号?$", "", s)


_SEP, _DIG, _LET = "・･,，、", "0-9０-９", "LlＬ号"
_CIRCUIT_NUMBERS = re.compile(
    r"(?:"
    r"[" + _DIG + r"]+(?:[" + _SEP + r"][" + _DIG + r"]+)*\s*[" + _LET + r"]"
    r"|"
    r"[" + _DIG + r"]+\s*[" + _LET + r"](?:\s*[" + _SEP + r"]\s*[" + _DIG + r"]+\s*[" + _LET + r"])+"
    r")\s*$")


def circuit_key(name) -> str:
    """A circuit's identity with its trailing circuit numbers removed.

    The operator writes a double circuit as '…線1・2L', a reading of the drawing as '…線1L,2L';
    both reduce to the same key.
    """
    s = str(name).replace("･", "・")
    return substation_key(_CIRCUIT_NUMBERS.sub("", s).strip())
