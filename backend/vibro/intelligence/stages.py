"""Transplanting window and growth stage of a paddy field, as ranges.

Rule based: no openly available survey links rice growth stages or transplanting dates to field boundaries, so nothing
here is trained or validated. Direct-seeded rice reaches each stage at a different age.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import config

MIN_VH_RISE = 3.0      # dB, from flooded field to closed canopy
MIN_EVI_RISE = 0.15
RISE_DAYS = 60
MIN_WIDTH, MAX_WIDTH = 10, 40  # days: narrower claims more than the sensors can show, wider says too little


def _radar_signal(df, start, as_of):
    from .features import radar

    r = radar(df)
    if len(r) < 4:
        return None
    d, vh = list(r.date), r.vh_db.to_numpy(float)
    best = None
    for i in range(len(vh) - 1):
        later = [k for k in range(i + 1, len(vh)) if (d[k] - d[i]).days <= RISE_DAYS]
        rise = max((vh[k] for k in later), default=-99) - vh[i]
        low = vh[i] <= vh[max(0, i - 1):i + 2].min()
        if low and rise >= MIN_VH_RISE and (best is None or rise > best[1]):
            best = (i, rise)
    if best is None:
        return None
    i = best[0]
    return {"source": "radar", "estimate": d[i], "from": d[i - 1] if i else start,
            "to": d[min(i + 1, len(d) - 1)], "rise": round(float(best[1]), 2)}


def _optical_signal(df, start, as_of):
    from .features import optical

    o = optical(df).dropna(subset=["evi", "lswi"])
    if len(o) < 3:
        return None
    d, evi, lswi = list(o.date), o.evi.to_numpy(float), o.lswi.to_numpy(float)
    best = None
    for i in np.flatnonzero((lswi + 0.05 >= evi) & (evi < 0.35)):  # Xiao et al.: water visible between plants
        later = [evi[k] for k in range(i + 1, len(d)) if (d[k] - d[i]).days <= RISE_DAYS]
        rise = max(later, default=-9) - evi[i]
        if rise >= MIN_EVI_RISE and (best is None or rise > best[1]):
            best = (i, rise)
    if best is None:
        return None
    i = best[0]
    return {"source": "optical", "estimate": d[i], "from": d[i - 1] if i else start,
            "to": d[min(i + 1, len(d) - 1)], "rise": round(float(best[1]), 3)}


def planting(df: pd.DataFrame, start: date, as_of: date, recorded: date | None = None) -> dict:
    """Transplanting window from the flooding-then-growth signal. `df` must already end at `as_of`."""
    none = {"estimate": None, "from": None, "to": None, "basis": [], "reason": None}
    if recorded is not None and recorded <= as_of:
        return none | {"estimate": recorded, "from": recorded, "to": recorded, "basis": ["field_record"]}
    if df.empty:
        return none | {"reason": "no_observations"}
    found = [x for x in (_radar_signal(df, start, as_of), _optical_signal(df, start, as_of)) if x]
    if not found:
        return none | {"reason": "no_flooding_then_growth_signal"}
    if len(found) == 2:
        a, b = found
        lo, hi = max(a["from"], b["from"]), min(a["to"], b["to"])
        if lo > hi:  # the sensors disagree: keep both possibilities
            lo, hi = min(a["from"], b["from"]), max(a["to"], b["to"])
    else:
        lo, hi = found[0]["from"], found[0]["to"]
    if (pad := MIN_WIDTH - (hi - lo).days) > 0:
        lo, hi = max(start, lo - timedelta(days=(pad + 1) // 2)), min(as_of, hi + timedelta(days=(pad + 1) // 2))
    if (hi - lo).days > MAX_WIDTH:
        return none | {"reason": f"window_{(hi - lo).days}_days_too_wide", "basis": found}
    return {"estimate": lo + (hi - lo) / 2, "from": lo, "to": hi, "basis": found, "reason": None}


def stage(p: dict, as_of: date) -> dict:
    """Share of the possible ages (days after transplanting) that falls in each stage."""
    c = config.load()["stages"]
    if p["estimate"] is None:
        return {"stage": "insufficient_evidence", "reason": p["reason"], "candidates": {}, "dat_range": None}
    lo, hi = max(0, (as_of - p["to"]).days), (as_of - p["from"]).days
    ages = np.arange(lo, max(lo, hi) + 1)
    shares = {s: float(np.mean((ages >= a) & (ages < b))) for s, (a, b) in c["dat"].items()}
    last = max(b for _, b in c["dat"].values())
    shares["past_maturity_or_harvested"] = float(np.mean(ages >= last))
    cand = {k: round(v, 2) for k, v in sorted(shares.items(), key=lambda x: -x[1]) if v > 0}
    top, share = next(iter(cand.items()))
    return {"stage": top if share >= 0.6 else "uncertain", "candidates": cand,
            "dat_range": [int(ages[0]), int(ages[-1])],
            "reason": None if share >= 0.6 else "ages_span_several_stages"}


def day_after_transplanting(p: dict, on: date) -> float | None:
    return None if p["estimate"] is None else (on - p["estimate"]).days


def stage_dates(p: dict) -> dict | None:
    if p["estimate"] is None:
        return None
    return {s: [str(p["from"] + timedelta(days=a)), str(p["to"] + timedelta(days=b))]
            for s, (a, b) in config.load()["stages"]["dat"].items()}
