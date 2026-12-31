"""Split conformal intervals for clustered time series.

Neighbouring squares in one season share weather, so their errors are not independent. Each zone-season-date group
therefore gets the same total weight, and the new case counts as one more group.
"""
from __future__ import annotations

import numpy as np

from . import config

FLOOR = 0.05  # indicator error that remains even for a perfectly observed field


def quantiles(scores: np.ndarray, groups: np.ndarray, level: float) -> tuple[float, float]:
    """Lower and upper score limits with (1 - level) / 2 in each tail; infinite when there are too few groups."""
    if len(scores) == 0:
        return -np.inf, np.inf
    u, idx, n = np.unique(groups, return_inverse=True, return_counts=True)
    w = 1 / n[idx] / (len(u) + 1)
    tail = (1 - level) / 2

    def upper(x):
        i = np.argsort(x)
        j = np.searchsorted(np.cumsum(w[i]), 1 - tail - 1e-12)
        return float(x[i][j]) if j < len(x) else np.inf

    return -upper(-scores), upper(scores)


def summary(y: np.ndarray, s: np.ndarray, expected: np.ndarray) -> tuple[float, float, int]:
    """Mean of expected minus observed over the first periods after the event, its scale, and the periods used."""
    c, k = config.load()["interval"], config.load()["indicator"]["pre_bins"]
    i = np.array([k + b for b in c["summary_bins"] if np.isfinite(y[k + b]) and np.isfinite(expected[k + b])], int)
    if len(i) < c["min_summary_bins"]:
        return np.nan, np.nan, len(i)
    p = 1 / s[i] ** 2
    return float(np.dot(p, expected[i] - y[i]) / p.sum()), float(np.sqrt(1 / p.sum() + FLOOR**2)), len(i)


def scale(s: np.ndarray) -> np.ndarray:
    return np.sqrt(s**2 + FLOOR**2)


def calibrate(rows: list[dict], level: float) -> dict:
    """`rows`: undisturbed cases with y, s, expected and group. Scores are expected minus observed, over the scale."""
    k, h = config.load()["indicator"]["pre_bins"], config.load()["indicator"]["post_bins"]
    out = {"level": level, "bins": [], "groups": len({r["group"] for r in rows}), "cases": len(rows)}
    for b in range(k, k + h):
        z = [((r["expected"][b] - r["y"][b]) / scale(r["s"][b]), r["group"]) for r in rows
             if np.isfinite(r["y"][b]) and np.isfinite(r["expected"][b])]
        out["bins"].append(quantiles(np.array([a for a, _ in z]), np.array([g for _, g in z]), level))
    z = [(d / c, r["group"]) for r in rows for d, c, _ in [summary(r["y"], r["s"], r["expected"])] if np.isfinite(d)]
    out["summary"] = quantiles(np.array([a for a, _ in z]), np.array([g for _, g in z]), level)
    out["summary_cases"] = len(z)
    return out


def band(expected: np.ndarray, s: np.ndarray, cal: dict) -> tuple[np.ndarray, np.ndarray]:
    """Where an undisturbed observation should fall. Empty where nothing was observed."""
    k = config.load()["indicator"]["pre_bins"]
    lo, hi = np.full(len(expected), np.nan), np.full(len(expected), np.nan)
    for b, (a, c) in enumerate(cal["bins"], k):
        if np.isfinite(expected[b]) and np.isfinite(s[b]):
            lo[b], hi[b] = expected[b] - c * scale(s[b]), expected[b] - a * scale(s[b])
    return np.clip(lo, 0, 1), np.clip(hi, 0, 1)


def deficit(y, s, expected, cal) -> dict:
    """Mean shortfall after the event with its interval. Positive: less canopy than expected."""
    d, c, n = summary(y, s, expected)
    if not np.isfinite(d):
        return {"value": None, "lower": None, "upper": None, "periods": n}
    a, b = cal["summary"]
    lo, hi = d - b * c, d - a * c
    return {"value": round(d, 4), "lower": round(max(lo, -1.0), 4), "upper": round(min(hi, 1.0), 4), "periods": n}
