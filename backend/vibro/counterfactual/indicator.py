"""Canopy condition indicator: 0 is bare or flooded ground, 1 a closed green canopy.

It describes how much green canopy the satellites see. It is not damage and not yield. Every value carries a standard
error, and a period without an observation stays empty.
"""
from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd

from ..intelligence import features
from . import config

COLS = ["date", "value", "sigma", "source"]


def optical_score(ndvi, evi) -> np.ndarray:
    c = config.load()["indicator"]
    parts = [np.clip((np.asarray(v, float) - lo) / (hi - lo), 0, 1) for v, (lo, hi) in
             ((ndvi, c["ndvi"]), (evi, c["evi"]))]
    return np.mean(parts, axis=0)  # NaN if either is missing


def _design(vv, vh) -> np.ndarray:
    """Quadratic in VH and in the VH-VV ratio, centred on typical paddy values."""
    a, b = (np.asarray(vh, float) + 18) / 4, (np.asarray(vh, float) - np.asarray(vv, float) + 7) / 3
    return np.column_stack([np.ones_like(a), a, b, a * a, b * b, a * b])


def pairs(df: pd.DataFrame) -> pd.DataFrame:
    """Radar and optical observations of the same field at most a few days apart."""
    o, r = features.optical(df), features.radar(df)
    if o.empty or r.empty:
        return pd.DataFrame(columns=["vv", "vh", "score"])
    o = o.assign(score=optical_score(o.ndvi, o.evi)).dropna(subset=["score"])
    rows = []
    for x in r.itertuples():
        gap = np.array([abs((d - x.date).days) for d in o.date])
        if len(gap) and gap.min() <= config.load()["indicator"]["pair_days"]:
            rows.append({"vv": x.vv_db, "vh": x.vh_db, "score": o.score.iloc[int(gap.argmin())]})
    return pd.DataFrame(rows, columns=["vv", "vh", "score"])


def fit_radar(p: pd.DataFrame) -> dict:
    x, y = _design(p.vv, p.vh), p.score.to_numpy(float)
    penalty = config.load()["indicator"]["ridge"] * np.diag([0, 1, 1, 1, 1, 1])
    beta = np.linalg.solve(x.T @ x + penalty, x.T @ y)
    return {"beta": [float(b) for b in beta], "sigma": float(np.std(y - x @ beta)), "pairs": len(p)}


def radar_score(model: dict, vv, vh) -> np.ndarray:
    return np.clip(_design(vv, vh) @ np.array(model["beta"]), 0, 1)


def observations(df: pd.DataFrame, model: dict) -> pd.DataFrame:
    """Indicator value of every usable observation of one field."""
    o, r = features.optical(df), features.radar(df)
    parts = []
    if len(o):
        parts.append(pd.DataFrame({"date": list(o.date), "value": optical_score(o.ndvi, o.evi),
                                   "sigma": config.load()["indicator"]["optical_sigma"], "source": "optical"}))
    if len(r):
        parts.append(pd.DataFrame({"date": list(r.date), "value": radar_score(model, r.vv_db, r.vh_db),
                                   "sigma": model["sigma"], "source": "radar"}))
    if not parts:
        return pd.DataFrame(columns=COLS)
    return pd.concat(parts, ignore_index=True).dropna(subset=["value"]).sort_values("date", ignore_index=True)


def binned(obs: pd.DataFrame, event: date, hidden: set[date] = frozenset()) -> tuple[np.ndarray, np.ndarray]:
    """Values and standard errors per 12-day period counted from the event. Nothing is interpolated.

    `hidden`: radar passes with water on the field, where backscatter no longer describes the canopy.
    """
    c = config.load()["indicator"]
    n = c["pre_bins"] + c["post_bins"]
    y, s = np.full(n, np.nan), np.full(n, np.nan)
    if obs.empty:
        return y, s
    days = np.array([(d - event).days for d in obs.date])
    k = days // c["bin_days"] + c["pre_bins"]  # floor division: day -1 belongs to the last period before the event
    ok = (k >= 0) & (k < n) & ~((obs.source == "radar").to_numpy() & np.array([d in hidden for d in obs.date]))
    v, sig, opt = obs.value.to_numpy(float), obs.sigma.to_numpy(float), (obs.source == "optical").to_numpy()
    for i in np.unique(k[ok]):
        est = []
        for m in (ok & (k == i) & opt, ok & (k == i) & ~opt):  # scenes of one sensor share their error
            if m.any():
                est.append((np.median(v[m]), sig[m][0]))
        w = np.array([1 / e[1] ** 2 for e in est])
        y[i], s[i] = np.dot(w, [e[0] for e in est]) / w.sum(), w.sum() ** -0.5
    return y, s
