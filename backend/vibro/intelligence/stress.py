"""Vegetation anomalies against the same field in earlier seasons, and against comparable fields.

An anomaly is a difference, not a diagnosis: no cause (pest, disease, nutrients, flood) is ever assigned.
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import config
from .features import optical, radar

INDICATORS = ("ndvi", "evi", "lswi", "vh_db")


def value_near(df: pd.DataFrame, indicator: str, day: date, orbit: tuple | None, before_only: bool) -> float | None:
    """Median of the usable observations around a day. Nothing is interpolated: no observation, no value."""
    w = config.load()["stress"]["window_days"]
    if indicator == "vh_db":
        r = df[(df.source == "sentinel1_grd") & df.usable.eq(True)]
        d = r[(r.orbit_pass == orbit[0]) & (r.relative_orbit == orbit[1])] if orbit else r.iloc[:0]
    else:
        d = optical(df)
    lo, hi = day - timedelta(days=w if not before_only else 2 * w), day + timedelta(days=0 if before_only else w)
    v = d[(d.date >= lo) & (d.date <= hi)][indicator].dropna()
    return float(v.median()) if len(v) else None


def _compare(current: float, ref: list[float], spread_floor: float) -> dict:
    c = config.load()["stress"]
    med = float(np.median(ref))
    spread = max(1.4826 * float(np.median(np.abs(np.array(ref) - med))), spread_floor)
    z = (current - med) / spread
    size = "anomaly" if abs(z) >= c["z_anomaly"] else "watch" if abs(z) >= c["z_watch"] else None
    return {"current": round(current, 3), "reference_median": round(med, 3), "reference_count": len(ref),
            "z": round(z, 2), "status": f"{size}_{'low' if z < 0 else 'high'}" if size else "within_range"}


def assess(current: pd.DataFrame, as_of: date, plant: date | None, past: list[dict], peers: list[dict]) -> dict:
    """`past` and `peers`: {"label", "df", "planting"}. Seasons align on days after transplanting when both sides have
    an estimate, otherwise on the calendar (which mixes growth stages, and is reported as such)."""
    c = config.load()["stress"]
    r = radar(current)
    orbit = (r.orbit_pass.iloc[0], r.relative_orbit.iloc[0]) if len(r) else None
    out = {"as_of": str(as_of), "cause": "not_determined", "history": {}, "comparable_fields": {}}

    def same_age(x):
        return x["planting"] + (as_of - plant) if plant and x["planting"] else None

    aged = [x for x in past if same_age(x)]
    stage_based = len(aged) >= c["min_reference"]
    out["alignment"] = "days_after_transplanting" if stage_based else "calendar_day_growth_stage_may_differ"
    groups = {"history": [(x["df"], same_age(x)) for x in aged] if stage_based else
              [(x["df"], as_of.replace(year=x["year"] + as_of.year - x["current_year"],
                                       day=min(as_of.day, 28))) for x in past],
              "comparable_fields": [(x["df"], as_of) for x in peers
                                    if plant and x["planting"] and abs((x["planting"] - plant).days) <= 15]}
    for name, ref in groups.items():
        for k in INDICATORS:
            cur = value_near(current, k, as_of, orbit, before_only=True)
            vals = [v for d, day in ref if (v := value_near(d, k, day, orbit, before_only=False)) is not None]
            if cur is None or len(vals) < c["min_reference"]:
                out[name][k] = {"status": "insufficient_evidence", "reference_count": len(vals), "current": cur}
            else:
                out[name][k] = _compare(cur, vals, c["min_spread"][k])
    # Calendar-matched seasons may be at another growth stage, so their differences are listed but decide nothing.
    decisive = ("history", "comparable_fields") if stage_based else ("comparable_fields",)
    found = [v["status"] for g in decisive for v in out[g].values()]
    judged = [f for f in found if f != "insufficient_evidence"]
    if not judged:
        out["condition"] = "insufficient_evidence"
    elif any(f == "anomaly_low" for f in judged):
        out["condition"] = "vegetation_below_reference"
    elif any(f.startswith(("anomaly", "watch")) for f in judged):
        out["condition"] = "minor_deviation"
    else:
        out["condition"] = "within_reference_range"
    return out
