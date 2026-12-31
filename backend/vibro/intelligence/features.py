"""Features of one field over one season, from observations up to `as_of` only. Missing stays missing (NaN)."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from . import config

OPTICAL = ("ndvi", "evi", "lswi")
WEATHER = ("rain_total", "rain_max_3d", "rain_days")
QUALITY = ("n_s1", "n_s2", "optical_gap_days", "radar_gap_days")


def clip(df: pd.DataFrame, start: date, as_of: date) -> pd.DataFrame:
    """The only door into the observations: nothing after `as_of` gets through. Dates are datetime.date."""
    return df[[start <= d <= as_of for d in df["date"]]]


def optical(df: pd.DataFrame) -> pd.DataFrame:
    o = df[(df.source == "sentinel2_sr") & df.usable.eq(True)].dropna(subset=["ndvi"])
    return o.sort_values("valid_fraction").drop_duplicates("date", keep="last").sort_values("date")


def radar(df: pd.DataFrame) -> pd.DataFrame:
    """One relative orbit only: another viewing angle changes backscatter as much as the crop does."""
    r = df[(df.source == "sentinel1_grd") & df.usable.eq(True)].dropna(subset=["vv_db", "vh_db"])
    if r.empty:
        return r
    n = r.groupby(["orbit_pass", "relative_orbit"]).date.nunique().sort_index()
    orbit, rel = n.idxmax()
    r = r[(r.orbit_pass == orbit) & (r.relative_orbit == rel)]
    return r.sort_values("valid_fraction").drop_duplicates("date", keep="last").sort_values("date")


def longest_gap(dates, start: date, as_of: date) -> int:
    edges = [start, *sorted(dates), as_of]
    return max((b - a).days for a, b in zip(edges, edges[1:], strict=False))


def _curve(prefix: str, days: np.ndarray, v: np.ndarray) -> dict:
    out = {f"{prefix}_{k}": np.nan for k in ("max", "min", "median", "std", "t_peak", "rise", "rate", "fall")}
    ok = ~np.isnan(v)
    days, v = days[ok], v[ok]
    if len(v) < 2:
        return out
    i = int(v.argmax())
    j = int(v[:i + 1].argmin())  # lowest point before the peak
    out |= {f"{prefix}_max": v[i], f"{prefix}_min": v.min(), f"{prefix}_median": np.median(v),
            f"{prefix}_std": v.std(ddof=1), f"{prefix}_t_peak": days[i], f"{prefix}_rise": v[i] - v[j],
            f"{prefix}_rate": (v[i] - v[j]) / (days[i] - days[j]) if i > j else 0.0, f"{prefix}_fall": v[i] - v[-1]}
    return out


def compute(df: pd.DataFrame, rain: pd.DataFrame | None, start: date, as_of: date) -> dict:
    """`df` has the columns of a Phase 2 season series (with `source`); `rain` has date and rainfall_mm."""
    if as_of <= start:
        raise ValueError("as_of must be after the season start")
    df = clip(df, start, as_of)
    o, r = optical(df), radar(df)
    day = lambda x: np.array([(d - start).days for d in x.date], float)  # noqa: E731
    f: dict[str, float] = {"days_elapsed": (as_of - start).days}
    for c in OPTICAL:
        f |= _curve(c, day(o), o[c].to_numpy(float))
    ndwi, wet = o.ndwi.to_numpy(float), (o.lswi - o.evi).to_numpy(float)
    f["ndwi_max"] = np.nanmax(ndwi) if np.isfinite(ndwi).any() else np.nan
    f["lswi_minus_evi_max"] = np.nanmax(wet) if np.isfinite(wet).any() else np.nan  # flooded soil under young rice
    vv, vh, t = r.vv_db.to_numpy(float), r.vh_db.to_numpy(float), day(r)
    f |= _curve("vh", t, vh) | _curve("vv", t, vv)
    enough = len(r) >= 3
    ratio = vh - vv
    f |= {"ratio_mean": ratio.mean() if enough else np.nan, "ratio_std": ratio.std(ddof=1) if enough else np.nan,
          "ratio_range": np.ptp(ratio) if enough else np.nan,
          "vv_vh_corr": np.corrcoef(vv, vh)[0, 1] if enough and vv.std() > 0 and vh.std() > 0 else np.nan,
          "vh_trend": np.polyfit(t, vh, 1)[0] if enough else np.nan,
          "vv_trend": np.polyfit(t, vv, 1)[0] if enough else np.nan,
          "vh_t_min": t[vh.argmin()] if enough else np.nan}
    from .stages import planting

    p = planting(df, start, as_of)
    f["planting_day"] = (p["estimate"] - start).days if p["estimate"] else np.nan
    f |= dict.fromkeys(WEATHER, np.nan)
    if rain is not None and len(rain):
        w = clip(rain, start, as_of).dropna(subset=["rainfall_mm"]).sort_values("date")
        if len(w) >= 0.9 * ((as_of - start).days + 1):  # a total over missing days would be too low
            x = w.set_index(pd.DatetimeIndex(w.date)).rainfall_mm
            f |= {"rain_total": x.sum(), "rain_max_3d": x.rolling("3D").sum().max(), "rain_days": float((x >= 5).sum())}
    f |= {"n_s1": len(r), "n_s2": len(o), "optical_gap_days": longest_gap(o.date, start, as_of),
          "radar_gap_days": longest_gap(r.date, start, as_of)}
    return {k: float(v) for k, v in f.items()}


def evidence(f: dict) -> list[str]:
    """Reasons why a season cannot be judged. Empty when either sensor alone suffices."""
    c = config.load()["features"]
    radar_ok = f["n_s1"] >= c["min_s1"]
    optical_ok = f["n_s2"] >= c["min_s2"] and f["optical_gap_days"] <= c["max_optical_gap_days"]
    if radar_ok or optical_ok:
        return []
    return [f"radar_scenes_{int(f['n_s1'])}_below_{c['min_s1']}",
            f"optical_scenes_{int(f['n_s2'])}_or_gap_{int(f['optical_gap_days'])}_days"]


def table(fields: pd.DataFrame, obs: pd.DataFrame, rain: pd.DataFrame) -> pd.DataFrame:
    """Features of every labelled field at every cut-off."""
    o, w = dict(iter(obs.groupby("uid"))), dict(iter(rain.groupby("uid")))
    empty, rows = obs.iloc[:0], []
    for r in fields.itertuples():
        start = date.fromisoformat(r.window_start)
        for days in config.load()["features"]["cutoff_days"]:
            f = compute(o.get(r.uid, empty), w.get(r.uid), start, start + timedelta(days=days))
            rows.append({"uid": r.uid, "set": r.set, "country": r.country, "block": r.block, "label": r.label,
                         "crop": r.crop, "cutoff": days, **f})
    return pd.DataFrame(rows)
