"""The estimator's constants, read from config/constants.toml."""
from __future__ import annotations

import pathlib
import tomllib
from dataclasses import dataclass

ROOT = pathlib.Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "config" / "constants.toml"

# The ten service areas, by the operator codes used in every input file. Tokyo is the calibration
# area.
AREAS = ("TEPCO", "KANSAI", "CHUBU", "TOHOKU", "KYUSHU", "CHUGOKU", "HOKKAIDO", "HOKURIKU",
         "SHIKOKU", "OKINAWA")
CALIBRATION_AREA = "TEPCO"
AREA_NAMES = {"HOKKAIDO": "Hokkaido", "TOHOKU": "Tohoku", "TEPCO": "Tokyo", "CHUBU": "Chubu",
              "HOKURIKU": "Hokuriku", "KANSAI": "Kansai", "CHUGOKU": "Chugoku",
              "SHIKOKU": "Shikoku", "KYUSHU": "Kyushu", "OKINAWA": "Okinawa"}


@dataclass(frozen=True)
class Constants:
    substation_list: dict
    balance: dict
    level: dict
    shape: dict
    pv: dict
    implementation: dict


def load(path: pathlib.Path | str = DEFAULT_CONFIG) -> Constants:
    with open(path, "rb") as f:
        c = tomllib.load(f)
    return Constants(**{k: c[k] for k in Constants.__dataclass_fields__})
