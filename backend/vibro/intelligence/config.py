from __future__ import annotations

import hashlib
import json
from datetime import date
from functools import lru_cache

from ..config import ROOT

PATH = ROOT / "configs/intelligence.json"
RAW = ROOT / "data/raw/labels"
OUT = ROOT / "data/processed/intelligence"


@lru_cache
def load() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8"))


def config_id(*sections: str) -> str:
    c = load()
    return hashlib.sha256(json.dumps({k: c[k] for k in sections}, sort_keys=True).encode()).hexdigest()[:16]


def feature_start(season: str, season_year: str) -> date:
    """First day of the observation window that the crop features use for this season."""
    m, d = (int(x) for x in load()["features"]["season_start"][season].split("-"))
    return date(int(season_year[:4]), m, d)
