"""One record per field and event date: the binned indicator, pre-event covariates and exposure flags."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

from ..intelligence import config as icfg
from ..intelligence import crop, features, flood, stages
from . import config, indicator


def max_3day(w: pd.DataFrame, start: date, end: date) -> float:
    """Largest 3-day rain total; NaN unless nearly every day has a value."""
    x = w[[start <= d <= end for d in w.date]].dropna(subset=["rainfall_mm"]).sort_values("date")
    if len(x) < 0.9 * ((end - start).days + 1):
        return float("nan")
    return float(x.set_index(pd.DatetimeIndex(x.date)).rainfall_mm.rolling("3D").sum().max())


def wet_passes(df: pd.DataFrame, event: date, end: date) -> tuple[list[dict], set[date], set[date]]:
    """Event-phase passes, passes that show water against their own baseline, and later passes with open water."""
    c = icfg.load()["flood"]
    horizon = event + timedelta(days=config.load()["indicator"]["bin_days"] * config.load()["indicator"]["post_bins"])
    sc, _ = flood.scenes(df, event, end)
    judged = [x for x in sc if x["phase"] == "event"]
    hit = {x["date"] for x in sc if x["phase"] != "before" and x["state"] in flood.EXPOSED}
    r = features.radar(df)
    late = r[(r.vv_db <= c["water_vv_db"]) & (r.vh_db <= c["water_vh_db"])]
    return judged, hit, {d for d in late.date if event <= d < horizon}


def record(df: pd.DataFrame, weather: pd.DataFrame, start: date, event: date, event_end: date, radar_model: dict,
           classifier: tuple, planted: date | None = None) -> dict:
    """Everything used for matching is computed from observations before the event."""
    before = event - timedelta(days=1)
    c, n = icfg.load()["flood"], config.load()["indicator"]
    pre = features.clip(df, start, before)
    p = stages.planting(pre, start, before, planted)
    f = features.compute(pre, weather[["date", "rainfall_mm"]], start, before)
    cls = crop.predict(*classifier, f)
    judged, hit, late = wet_passes(df, event, event_end)
    obs = indicator.observations(df, radar_model)
    y, s = indicator.binned(obs, event, hit)
    # Which values rest on an optical scene; radar alone says little about the canopy.
    optical = np.isfinite(indicator.binned(obs[obs.source == "optical"], event)[0])
    states = {x["state"] for x in judged}
    rain_event = max_3day(weather, event - timedelta(days=c["rain_lag_days"]), event_end)
    horizon = event + timedelta(days=n["bin_days"] * n["post_bins"] - 1)
    why = []
    if not judged:
        why.append("no_radar_pass_with_baseline")
    if states & {*flood.EXPOSED, "already_wet"}:
        why.append("water_signal_at_event")
    if late:
        why.append("open_water_later")
    if not rain_event < c["heavy_rain_3d_mm"]:  # also true for missing rain
        why.append("heavy_or_unknown_rain")
    wx = weather[[start <= d <= before for d in weather.date]]
    return {"y": y, "s": s, "optical": optical, "planting": p["estimate"], "stage": stages.stage(p, before)["stage"],
            "crop_class": cls["class"], "paddy_probability": cls["paddy_probability"],
            "rain_pre": f["rain_total"],
            "radiation_pre": float(wx.radiation_mj.mean()) if "radiation_mj" in wx else np.nan,
            "rain_event": rain_event, "rain_horizon": max_3day(weather, event, min(horizon, max(weather.date))),
            "not_clean": why}


def disturbed(r) -> bool:
    """Not usable as a placebo: water signal or heavy rain at any time in the period that is judged."""
    return bool(len(r["not_clean"])) or not r["rain_horizon"] < icfg.load()["flood"]["heavy_rain_3d_mm"]
