from __future__ import annotations

import calendar
import hashlib
import json
from datetime import date
from functools import lru_cache

from ..config import ROOT

PATH = ROOT / "configs/pipeline.json"


@lru_cache
def load() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8"))


def satellite_config_id() -> str:
    """Changes whenever a setting that affects satellite values changes, so results never mix silently."""
    return hashlib.sha256(json.dumps(load()["satellite"], sort_keys=True).encode()).hexdigest()[:16]


def season_window(season: str, season_year: str) -> tuple[date, date]:
    windows = load()["season_windows"]
    if season not in windows or season.startswith("_"):
        raise ValueError(f"unknown season {season!r}")
    y = int(season_year[:4])
    if len(season_year) != 7 or season_year[4] != "-" or int(season_year[5:]) != (y + 1) % 100:
        raise ValueError("season_year must look like 2025-26")
    (sm, sd), (em, ed) = ((int(p) for p in w.split("-")) for w in windows[season])
    ey = y if (em, ed) > (sm, sd) else y + 1
    if (em, ed) == (2, 28):
        ed = calendar.monthrange(ey, 2)[1]
    return date(y, sm, sd), date(ey, em, ed)
