"""From curves to deficits, and the decision to answer or to say "Cannot tell".

All deficits are differences in the canopy indicator (0-1). None of them is physical damage, yield loss or money.
"""
from __future__ import annotations

import numpy as np

from . import config, intervals

INSPECT = "Human inspection of the field is recommended."
NOTE = "Experimental vegetation deficit. Not confirmed damage, not yield loss, not a basis for compensation."


def _num(x, n=4):
    return None if x is None or not np.isfinite(x) else round(float(x), n)


def supported_share(exposure: dict) -> tuple[float, str]:
    """Largest share of the canopy that the water evidence can explain."""
    ok = config.load()["attribution"]["supporting"]
    if exposure["status"] not in ok:
        return 0.0, "exposure_does_not_support_attribution"
    f = exposure.get("exposed_fraction")
    if f is not None:
        return float(f), "share_of_pixels_with_a_water_signal"
    return 1.0, "whole_field_signal_pixel_share_unknown"


def deficits(y, s, expected, reference, cal, exposure: dict) -> dict:
    """total = pre-existing carried forward + attributed + unexplained, for the first periods after the event.

    pre-existing: how far the field already was below comparable growth. The expected curve starts from the real
    condition before the event, so this part never enters the attributed deficit.
    """
    k, c = config.load()["indicator"]["pre_bins"], config.load()["interval"]
    short = intervals.deficit(y, s, expected, cal)
    i = np.array([k + b for b in c["summary_bins"] if np.isfinite(y[k + b]) and np.isfinite(expected[k + b])], int)
    last = [j for j in range(k) if np.isfinite(y[j]) and np.isfinite(reference[j])][-2:]
    pre = float(np.average(reference[last] - y[last], weights=1 / s[last] ** 2)) if last else np.nan
    out = {"pre_existing": _num(max(pre, 0) if np.isfinite(pre) else np.nan), "shortfall_after_event": short,
           "reference_note": "comparable growth in unaffected fields or earlier seasons; not an ideal healthy crop"}
    if short["value"] is None:
        return out | {"total_after_event": None, "attributed": None, "unexplained": None, "recovery": None}
    p = 1 / s[i] ** 2
    ref = reference[i]
    total = float(np.dot(p, ref - y[i]) / p.sum()) if np.isfinite(ref).all() else np.nan
    share, basis = supported_share(exposure)
    # Even complete canopy loss on the wet pixels cannot exceed this.
    ceiling = share * float(np.dot(p, expected[i]) / p.sum())
    lim = lambda v: _num(min(max(v, 0.0), ceiling))  # noqa: E731
    seen = short["lower"] > 0
    att = {"value": lim(short["value"]) if seen else 0.0, "lower": lim(short["lower"]), "upper": lim(short["upper"]),
           "ceiling": _num(ceiling), "ceiling_basis": basis}
    return out | {"total_after_event": _num(max(total, 0) if np.isfinite(total) else np.nan), "attributed": att,
                  "unexplained": _num(max(short["value"], 0) - att["value"]), "recovery": recovery(y, s, expected, cal)}


def recovery(y, s, expected, cal) -> dict | None:
    """Share of the largest shortfall that was regained by the last observed period."""
    k = config.load()["indicator"]["pre_bins"]
    i = np.array([j for j in range(k, len(y)) if np.isfinite(y[j]) and np.isfinite(expected[j])], int)
    lo, _ = intervals.band(expected, s, cal)
    if len(i) < 2 or not (y[i] < lo[i]).any():
        return None
    gap = expected[i] - y[i]
    j = int(gap.argmax())
    return {"peak_deficit": _num(gap[j]), "peak_period": int(i[j] - k), "last_deficit": _num(gap[-1]),
            "last_period": int(i[-1] - k), "recovered_share": _num(np.clip(1 - max(gap[-1], 0) / gap[j], 0, 1), 3)}


def judge(r: dict) -> dict:
    """`r`: crop_class, exposure, prediction, method, deficits, optical_before, optical_after,
    date_tested, engine.

    Every reason that applies is listed. Any reason that blocks makes the answer "Cannot tell".
    """
    c, d, why = config.load()["attribution"], r["deficits"], []
    x, p, method = r["exposure"], r["prediction"], r["method"]
    if r["crop_class"] != "paddy":
        why.append("crop_not_identified_as_paddy")
    if not r["engine"]["placebo_passed"]:
        why.append("placebo_validation_failed")
    if not r["date_tested"]:
        why.append("no_placebo_validation_for_this_time_of_season")
    if d["shortfall_after_event"]["value"] is None:
        why.append("no_expected_curve_or_too_few_observations_after_event")
    if method != r["engine"]["method"]:
        why.append(f"validated_method_unavailable_curve_from_{method}")
    if p["matched"]["reason"]:
        why.append(p["matched"]["reason"])
    if p["historical"]["reason"] and method in ("ensemble", "historical_season", "seasonal_average"):
        why.append(p["historical"]["reason"])
    rmse = [v for v in p["backtest_rmse"].values() if v is not None]
    if rmse and min(rmse) > c["max_backtest_rmse"]:
        why.append("field_was_not_predictable_before_the_event")
    if r["optical_before"] < c["min_optical_before"] or r["optical_after"] < c["min_optical_after"]:
        why.append("too_few_optical_observations")
    v = d["shortfall_after_event"]
    if v["value"] is not None and v["upper"] - v["lower"] > c["max_interval_width"]:
        why.append("uncertainty_too_large")
    seen = v["value"] is not None and v["lower"] > 0
    if x["status"] in ("insufficient_evidence", *c["ambiguous"]):
        why.append(f"exposure_evidence_unreliable_{x['status']}")
    elif seen and x["status"] not in c["supporting"]:
        why.append(f"deficit_without_supporting_exposure_{x['status']}")
    if why:
        return {"verdict": "cannot_tell", "answer": "Cannot tell", "reasons": why, "recommendation": INSPECT,
                "note": NOTE}
    if not seen:
        return {"verdict": "no_deficit_beyond_uncertainty", "answer": "No deficit beyond normal variation was found",
                "reasons": [], "recommendation": None, "note": NOTE}
    return {"verdict": "experimental_deficit", "answer": "A deficit coincides with the flood exposure", "reasons": [],
            "recommendation": INSPECT, "note": NOTE}
