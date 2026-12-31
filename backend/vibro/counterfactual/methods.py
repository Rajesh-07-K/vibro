"""Expected indicator after the event, from each method. `t` is a target record, `pool` a table of control records.

Bins before `o` (default 0, the event) are the only target values a method may read. Controls and past seasons
supply the course afterwards. Missing bins get no weight; they are never filled.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import nnls

from . import config

BASELINES = ("before_after", "seasonal_average", "difference_in_differences", "synthetic_control")
MEMBERS = ("matched_fields", "historical_season")


def _cfg():
    c = config.load()
    return c["indicator"]["pre_bins"], c["indicator"]["post_bins"], c["matching"], c["prediction"]


def _pre(t, o: int = 0) -> np.ndarray:
    """Indices of the observed target bins before bin `o`."""
    k = _cfg()[0] + o
    return np.flatnonzero(np.isfinite(t["y"][:k]))


def average(d: np.ndarray, w: np.ndarray) -> np.ndarray:
    """Weighted mean over the rows observed in each bin; empty where less than half of the weight is observed."""
    m = np.isfinite(d)
    tot = (w[:, None] * m).sum(0)
    with np.errstate(invalid="ignore", divide="ignore"):
        out = (w[:, None] * np.where(m, d, 0)).sum(0) / tot
    return np.where(tot >= 0.5 * w.sum(), out, np.nan)


def simplex(y: np.ndarray, d: np.ndarray, precision: np.ndarray, ridge: float) -> np.ndarray:
    """Non-negative weights that sum to one: min |p (y - w d)|^2 + ridge |w|^2."""
    n = len(d)
    big = 1e3
    a = np.vstack([(d * precision).T, np.sqrt(ridge) * np.eye(n), big * np.ones(n)])
    w, _ = nnls(a, np.concatenate([y * precision, np.zeros(n), [big]]))
    return w / w.sum()


def dtw(y: np.ndarray, d: np.ndarray, p: np.ndarray, band: int) -> np.ndarray:
    """Mean absolute difference along the best warping path, restricted to `band` steps, for every row of d."""
    n = len(y)
    cost = np.full((n + 1, n + 1, len(d)), np.inf)
    cost[0, 0] = 0
    for i in range(1, n + 1):
        for j in range(max(1, i - band), min(n, i + band) + 1):
            step = p[i - 1] * np.abs(y[i - 1] - d[:, j - 1])
            cost[i, j] = step + np.minimum(np.minimum(cost[i - 1, j], cost[i, j - 1]), cost[i - 1, j - 1])
    return cost[n, n] / p.sum()


def _precision(t, i) -> np.ndarray:
    p = 1 / t["s"][i]
    return p / p.mean()


def anchored(t, curve: np.ndarray, o: int) -> np.ndarray:
    """Start from the real condition: carry the gap at the last two observed bins forward, fading with time."""
    k = _cfg()[0]
    decay = t.get("decay", _cfg()[3]["anchor_decay"])
    i = [j for j in _pre(t, o) if np.isfinite(curve[j])][-2:]
    if not i:
        return np.full(len(curve), np.nan)
    p = 1 / t["s"][i] ** 2
    gap = np.dot(p, t["y"][i] - curve[i]) / p.sum()
    ahead = np.maximum(np.arange(len(curve)) - (k + o) + 1, 0)
    return np.clip(curve + gap * decay ** ahead, 0, 1)


def _complete(pool: pd.DataFrame, i: np.ndarray) -> pd.DataFrame:
    return pool[[bool(np.isfinite(y[i]).all()) for y in pool.y]] if len(pool) else pool


def clean_controls(pool: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Fields that look like paddy and show no sign of water, heavy rain or missing radar at the event."""
    clean = pool.not_clean.map(len) == 0
    paddy = pool.crop_class == "paddy"
    n = {"pool": len(pool), "exposed_or_uncertain": int((~clean).sum()),
         "not_identified_as_paddy": int((clean & ~paddy).sum())}
    return pool[clean & paddy], n


def comparable(t, pool: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Pre-event restrictions. A covariate that nobody recorded is reported, not assumed to match."""
    c, n = _cfg()[2], {}

    def keep(name, ok):
        nonlocal pool
        n[name] = int((~ok).sum())
        pool = pool[ok]

    if t["planting"] is not None:
        gap = pool.planting.map(lambda d: abs((d - t["planting"]).days) if d is not None and d == d else np.inf)
        keep("planting_period", gap <= c["max_planting_difference_days"])
    if np.isfinite(t.get("elevation_m", np.nan)):
        keep("terrain", (pool.elevation_m - t["elevation_m"]).abs() <= c["max_elevation_difference_m"])
    if np.isfinite(t["rain_pre"]):
        keep("weather", (pool.rain_pre - t["rain_pre"]).abs() <= c["max_rain_difference_mm"])
    for k in ("variety", "irrigation"):
        if t.get(k) and k in pool:
            keep(k, pool[k] == t[k])
        else:
            n[k] = "not_recorded"
    if t["planting"] is None:
        n["planting_period"] = "target_unknown"
    return pool, n


def before_after(t, o=0):
    k, h, _, _ = _cfg()
    i = _pre(t, o)[-2:]
    out = np.full(k + h, np.nan)
    if len(i):
        p = 1 / t["s"][i] ** 2
        out[:] = np.dot(p, t["y"][i]) / p.sum()
    return out


def difference_in_differences(t, clean, o=0):
    i = _pre(t, o)
    d = _complete(clean, i)
    if len(d) < _cfg()[2]["min_controls"] or not len(i):
        return np.full(len(t["y"]), np.nan)
    m, p = average(np.stack(d.y), np.ones(len(d))), 1 / t["s"][i] ** 2
    return np.clip(m + np.dot(p, t["y"][i] - m[i]) / p.sum(), 0, 1)


def synthetic_control(t, clean, o=0):
    c, i = _cfg()[2], _pre(t, o)
    d = _complete(clean, i)
    if len(d) < c["min_controls"] or len(i) < 2:
        return np.full(len(t["y"]), np.nan)
    y = np.stack(d.y)
    return average(y, simplex(t["y"][i], y[:, i], _precision(t, i), c["plain_ridge"]))


def matched_fields(t, candidates, o=0) -> tuple[np.ndarray, dict]:
    """Nearest controls by restricted DTW on the pre-event curve, combined by ridge synthetic control and anchored."""
    c, i = _cfg()[2], _pre(t, o)
    none = np.full(len(t["y"]), np.nan)
    if len(i) < c["min_pre_bins"] - (o < 0):
        return none, {"reason": "too_few_pre_event_observations", "controls": 0}
    d = _complete(candidates, i)
    if len(d):
        dist = dtw(t["y"][i], np.stack(d.y)[:, i], _precision(t, i), c["dtw_band_bins"])
        d = d.assign(dtw=dist)[dist <= c["max_dtw"]].nsmallest(c["neighbours"], "dtw")
    if len(d) < c["min_controls"]:
        return none, {"reason": "too_few_comparable_unaffected_fields", "controls": len(d)}
    y = np.stack(d.y)
    w = simplex(t["y"][i], y[:, i], _precision(t, i), c["matched_ridge"])
    used = [{"uid": u, "weight": round(float(a), 3), "dtw": round(float(b), 3)}
            for u, a, b in sorted(zip(d.uid, w, d.dtw, strict=True), key=lambda x: -x[1]) if a > 0.001]
    return anchored(t, average(y, w), o), {"reason": None, "controls": len(d), "weights": used}


def seasonal_average(t, past):
    y = [p["calendar_y"] for p in past]
    if len(y) < _cfg()[2]["min_past_seasons"]:
        return np.full(len(t["y"]), np.nan)
    return average(np.stack(y), np.ones(len(y)))


def historical_season(t, past, o=0) -> tuple[np.ndarray, dict]:
    """Earlier seasons of the same field at the same crop age, weighted by likeness of growth and weather so far."""
    c, i, rows = _cfg()[2], _pre(t, o), []
    for p in past:
        j = [k for k in i if np.isfinite(p["y"][k])]
        if p["clean"] and len(j) >= 2:
            fit = np.average(np.abs(t["y"][j] - p["y"][j]), weights=_precision(t, j))
            env = abs(p["rain_pre"] - t["rain_pre"]) / c["max_rain_difference_mm"]
            rows.append((p, np.exp(-fit / 0.1) * np.exp(-0.5 * (env if np.isfinite(env) else 1.0))))
    if len(rows) < c["min_past_seasons"] or not len(i):
        return np.full(len(t["y"]), np.nan), {"reason": "too_few_unaffected_past_seasons", "seasons": len(rows)}
    w = np.array([r[1] for r in rows])
    w = w / w.sum()
    info = [{"season_year": p["season_year"], "weight": round(float(a), 3), "aligned_by": p["aligned_by"]}
            for (p, _), a in zip(rows, w, strict=True)]
    return anchored(t, average(np.stack([p["y"] for p, _ in rows]), w), o), {
        "reason": None, "seasons": len(rows), "weights": info}


def backtest(t, predict) -> float:
    """Mean squared error when the method predicts the last bins before the event from earlier ones only."""
    k, err = _cfg()[0], []
    for o in _cfg()[3]["backtest_origins"]:
        y = predict(o)
        for j in range(k + o, k):
            if np.isfinite(t["y"][j]) and np.isfinite(y[j]):
                err.append(((y[j] - t["y"][j]) ** 2, 1 / t["s"][j] ** 2))
    return float(np.average([e for e, _ in err], weights=[w for _, w in err])) if len(err) >= 2 else float("nan")


def predict_all(t, pool: pd.DataFrame, past: list[dict], simulated: np.ndarray | None = None) -> dict:
    """Curves of every method, and the ensemble weighted by pre-event backtest error."""
    clean, dropped = clean_controls(pool)
    cand, restricted = comparable(t, clean)
    curves = {"before_after": before_after(t), "seasonal_average": seasonal_average(t, past),
              "difference_in_differences": difference_in_differences(t, clean),
              "synthetic_control": synthetic_control(t, clean)}
    curves["matched_fields"], m = matched_fields(t, cand)
    curves["historical_season"], h = historical_season(t, past)
    mse = {"matched_fields": backtest(t, lambda o: matched_fields(t, cand, o)[0]),
           "historical_season": backtest(t, lambda o: historical_season(t, past, o)[0])}
    if simulated is not None:  # only ever passed for a validated local parameter set
        curves["crop_simulation"] = anchored(t, simulated, 0)
        mse["crop_simulation"] = backtest(t, lambda o: anchored(t, simulated, o))
    ok = [k for k in mse if np.isfinite(mse[k]) and np.isfinite(curves[k][-_cfg()[1]:]).any()]
    w = {k: 1 / (mse[k] + 1e-3) for k in ok}
    w = {k: v / sum(w.values()) for k, v in w.items()}
    curves["ensemble"] = (average(np.stack([curves[k] for k in ok]), np.array([w[k] for k in ok])) if ok else
                          np.full(len(t["y"]), np.nan))
    ref = cand if len(cand) >= _cfg()[2]["min_controls"] else clean.iloc[:0]
    reference = average(np.stack(ref.y), np.ones(len(ref))) if len(ref) else seasonal_average(t, past)
    return {"curves": curves, "matched": m, "historical": h, "excluded": dropped | {"restrictions": restricted},
            "backtest_rmse": {k: None if not np.isfinite(v) else round(v**0.5, 4) for k, v in mse.items()},
            "weights": {k: round(v, 3) for k, v in w.items()}, "reference": reference,
            "reference_basis": "comparable_unaffected_fields" if len(ref) else "own_earlier_seasons"}
