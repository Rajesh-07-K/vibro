from __future__ import annotations

import hashlib
import json
from functools import lru_cache

from ..config import ROOT

PATH = ROOT / "configs/counterfactual.json"
OUT = ROOT / "data/processed/counterfactual"


@lru_cache
def load() -> dict:
    return json.loads(PATH.read_text(encoding="utf-8"))


def config_id(*sections: str) -> str:
    c = load()
    return hashlib.sha256(json.dumps({k: c[k] for k in sections}, sort_keys=True).encode()).hexdigest()[:16]
