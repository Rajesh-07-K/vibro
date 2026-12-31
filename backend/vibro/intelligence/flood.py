"""Flood exposure from Sentinel-1, same-orbit baselines, rain, terrain and growth stage.

The result describes water seen by radar at overpass times. It is not damage, and "no signal" is not "no flood":
water can come and go between two passes.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta

import pandas as pd

from ..pipeline import satellite as sat
from ..pipeline.retry import with_retry
from . import config

EXPOSED = ("open_water", "vv_increase")
CLASSES = {0: "not_observed", 1: "no_signal", 2: "open_water_signal", 3: "vv_increase_signal", 4: "usual_water",
           5: "signal_in_seasonal_water"}
GROWN = ("vegetative", "reproductive", "grain_filling", "maturity")


def scenes(df: pd.DataFrame, start: date, end: date) -> tuple[list[dict], list[str]]:
    """Every scene compared with the pre-event median of its own relative orbit.

    phase: `before` is the last pass before the event and `after` a pass later than the event window; both only help to
    bound the duration. Exposure itself is judged on `event` passes.
    """
    c = config.load()["flood"]
    r = df[(df.source == "sentinel1_grd") & df.usable.eq(True)].dropna(subset=["vv_db", "vh_db"])
    r = r.sort_values("valid_fraction").drop_duplicates(["date", "relative_orbit"], keep="last")
    out, notes = [], []
    for (orbit, rel), d in r.groupby(["orbit_pass", "relative_orbit"]):
        base = d[(d.date >= start - timedelta(days=c["baseline_days"])) & (d.date < start)]
        event_end = end + timedelta(days=c["after_days"])
        during = d[(d.date >= start) & (d.date <= end + timedelta(days=c["dry_pass_search_days"]))]
        if len(base) < c["min_baseline_scenes"]:
            if len(during):
                notes.append(f"orbit_{int(rel)}_has_only_{len(base)}_baseline_scenes")
            continue
        vv0, vh0 = base.vv_db.median(), base.vh_db.median()
        wet_before = vv0 <= c["water_vv_db"] and vh0 <= c["water_vh_db"]
        for x in pd.concat([base.tail(1), during]).itertuples():
            dvv, dvh = x.vv_db - vv0, x.vh_db - vh0
            water = x.vv_db <= c["water_vv_db"] and x.vh_db <= c["water_vh_db"]
            state = ("already_wet" if water and wet_before else
                     "open_water" if water and dvv <= -c["drop_db"] else
                     "vv_increase" if dvv >= c["double_bounce_vv_db"] and dvv > dvh else "no_signal")
            phase = "before" if x.date < start else "event" if x.date <= event_end else "after"
            out.append({"date": x.date, "phase": phase, "orbit": f"{orbit.lower()}_{int(rel)}",
                        "vv_db": round(x.vv_db, 2),
                        "vh_db": round(x.vh_db, 2), "vv_change_db": round(dvv, 2), "vh_change_db": round(dvh, 2),
                        "baseline_scenes": len(base), "state": state})
    return sorted(out, key=lambda x: (x["date"], x["orbit"])), notes


def rain_support(weather: dict[str, pd.DataFrame], start: date, end: date) -> dict:
    """Largest 3-day total of each rain source around the event. Sources are kept apart because they disagree."""
    c, out = config.load()["flood"], {}
    for name, w in weather.items():
        w = w[(w.date >= start - timedelta(days=c["rain_lag_days"])) & (w.date <= end)].dropna(subset=["rainfall_mm"])
        if len(w) < 3:
            continue
        x = w.sort_values("date").set_index(pd.DatetimeIndex(w.sort_values("date").date)).rainfall_mm
        s = x.rolling("3D").sum()
        out[name] = {"max_3day_mm": round(float(s.max()), 1), "ending": str(s.idxmax().date()),
                     "event_total_mm": round(float(x.sum()), 1)}
    v = [o["max_3day_mm"] >= c["heavy_rain_3d_mm"] for o in out.values()]
    return {"sources": out, "heavy": "unknown" if not v else "yes" if all(v) else "disputed" if any(v) else "no"}


def duration(sc: list[dict]) -> dict:
    """Bounded by the passes: at least first to last wet pass, at most the dry passes on either side."""
    wet = [i for i, s in enumerate(sc) if s["state"] in EXPOSED and s["phase"] == "event"]
    if not wet:
        return {"min_days": None, "max_days": None, "reason": "no_wet_pass"}
    i = j = wet[0]
    while j + 1 < len(sc) and sc[j + 1]["state"] in EXPOSED:
        j += 1
    low = (sc[j]["date"] - sc[i]["date"]).days
    if i == 0 or j == len(sc) - 1:
        return {"min_days": low, "max_days": None, "first_wet": str(sc[i]["date"]), "last_wet": str(sc[j]["date"]),
                "reason": "no_dry_pass_before" if i == 0 else "no_dry_pass_after"}
    return {"min_days": low, "max_days": (sc[j + 1]["date"] - sc[i - 1]["date"]).days, "reason": None,
            "first_wet": str(sc[i]["date"]), "last_wet": str(sc[j]["date"])}


def depth(states: set[str], stage: dict, observed: list[tuple[float, float]] | None = None) -> dict:
    """Only what the evidence supports. Terrain is not used: its error (metres) dwarfs a flood in a paddy field."""
    none = {"min_cm": None, "max_cm": None}
    if observed:
        return {"min_cm": min(a for a, _ in observed), "max_cm": max(b for _, b in observed),
                "basis": "field_observation"}
    if not states & set(EXPOSED):
        return none | {"basis": None, "reason": "no_water_signal"}
    h = config.load()["stages"]["height_cm"]
    cand = [s for s in stage["candidates"] if s in h]
    if not cand or len(cand) != len(stage["candidates"]) or stage["dat_range"] is None:
        return none | {"basis": None, "reason": "crop_height_unknown"}
    lo, hi = min(h[s][0] for s in cand), max(h[s][1] for s in cand)
    if "open_water" in states:  # smooth water where the canopy should be: at least about canopy height
        return {"min_cm": lo, "max_cm": None, "basis": "canopy_not_visible", "assumed_crop_height_cm": [lo, hi],
                "reason": "upper_limit_not_observable"}
    return {"min_cm": 0, "max_cm": hi, "basis": "canopy_still_visible", "assumed_crop_height_cm": [lo, hi],
            "reason": None}


def classify(sc: list[dict], rain: dict, stage: dict, context: dict | None, fraction: float | None = None,
             ) -> tuple[str, str, list[str]]:
    c = config.load()["flood"]
    sc = [s for s in sc if s["phase"] == "event"]
    if not sc:
        return "insufficient_evidence", "none", ["no_event_scene_with_same_orbit_baseline"]
    if context and (context.get("water_occurrence") or 0) >= c["permanent_water_occurrence"]:
        return "usual_water_area", "medium", ["surface_water_was_present_most_of_1984_2021"]
    states, why = {s["state"] for s in sc}, []
    st, heavy = stage["stage"], rain["heavy"]
    wet = sum(s["state"] in EXPOSED for s in sc)
    if not states & set(EXPOSED):
        if "already_wet" in states:
            return "wet_before_event", "low", ["water_present_in_pre_event_baseline_irrigation_or_earlier_rain"]
        why = ["water_between_passes_would_be_missed"]
        why += ["heavy_rain_reported"] if heavy in ("yes", "disputed") else []
        if fraction is not None and fraction >= c["min_exposed_fraction"]:
            return "partial_water_signal", "low", [f"{fraction:.0%}_of_pixels_but_not_the_field_average",
                                                   f"rain_{heavy}"]
        return "no_signal_at_overpass", "low" if heavy != "no" else "medium", why
    why += [f"rain_{heavy}", f"stage_{st}", f"{wet}_of_{len(sc)}_passes_wet"]
    if context and (context.get("water_occurrence") or 0) >= c["seasonal_water_occurrence"]:
        why.append("seasonal_water_is_usual_here")
    if st in ("insufficient_evidence", "uncertain", "past_maturity_or_harvested"):
        # A harvested or ploughed field changes backscatter too.
        return "water_signal_crop_stage_unclear", "low", why
    if st == "establishment":  # fields are flooded on purpose at transplanting
        return ("possible_flood_during_establishment" if heavy == "yes" else "routine_flooding_likely"), "low", why
    if "open_water" in states:
        if heavy == "no":
            return "water_signal_without_rain_support", "low", why
        return "possible_harmful_submergence", "medium" if heavy == "yes" and wet >= 2 else "low", why
    if heavy == "yes":
        return "possible_standing_water_under_canopy", "low", why
    return "routine_irrigation_likely", "low", why


# --- Earth Engine: surroundings and map --------------------------------------

def context(geom) -> dict:
    """Usual surface water (JRC, 1984-2021) and height relative to a 1 km ring. Heights include crops and buildings."""
    import ee

    from ..pipeline import config as pcfg

    g = sat.to_ee(geom)
    ring = g.buffer(1000).difference(g.buffer(60), 1)
    water = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0)
    col = ee.ImageCollection(pcfg.load()["dem"]["collection"]).filterBounds(g.buffer(1000)).select("DEM")
    proj = col.first().projection()
    dem = col.mosaic().setDefaultProjection(proj)
    r = with_retry(ee.Dictionary({
        "occ": water.reduceRegion(ee.Reducer.mean(), g, 30).get("occurrence"),
        "z": dem.reduceRegion(ee.Reducer.mean(), g, crs=proj).get("DEM"),
        "ring": dem.reduceRegion(ee.Reducer.percentile([10, 50, 90]), ring, crs=proj)}).getInfo)
    rg = r["ring"]
    return {"water_occurrence": round(r["occ"], 1), "elevation_m": round(r["z"], 2),
            "height_above_surroundings_m": round(r["z"] - rg["DEM_p50"], 2),
            "surroundings_p10_p90_m": [round(rg["DEM_p10"], 2), round(rg["DEM_p90"], 2)],
            "datasets": ["JRC/GSW1_4/GlobalSurfaceWater", pcfg.load()["dem"]["collection"]],
            "note": "differences below about 2 m are within the error of the elevation model"}


def exposure_image(geom, start: date, end: date):
    """Class image (see CLASSES) from every relative orbit with enough baseline scenes, and what went into it."""
    import ee

    c, g = config.load()["flood"], sat.to_ee(geom)
    col = sat.s1_collection().filterBounds(g)
    t0, t1 = start - timedelta(days=c["baseline_days"]), end + timedelta(days=c["after_days"] + 1)
    allsc = col.filterDate(str(t0), str(t1))
    meta = with_retry(ee.Dictionary({"rel": allsc.aggregate_array("relativeOrbitNumber_start"),
                                     "pass": allsc.aggregate_array("orbitProperties_pass"),
                                     "t": allsc.aggregate_array("system:time_start")}).getInfo)
    m = pd.DataFrame(meta)
    if m.empty:
        return None, {"orbits": {}}
    m["date"] = pd.to_datetime(m.t, unit="ms").dt.date
    used, layers = {}, []

    def smooth(i):  # speckle: 3 x 3 mean in linear power
        lin = ee.Image(10).pow(i.select(["VV", "VH"]).divide(10))
        return lin.focalMean(1.5, "square", "pixels").log10().multiply(10).copyProperties(i, ["system:time_start"])

    for (p, rel), d in m.groupby(["pass", "rel"]):
        nb, ne = d[d.date < start].date.nunique(), d[d.date >= start].date.nunique()
        if nb < c["min_baseline_scenes"] or ne == 0:
            continue
        s = allsc.filter(ee.Filter.And(ee.Filter.eq("relativeOrbitNumber_start", int(rel)),
                                       ee.Filter.eq("orbitProperties_pass", p))).map(smooth)
        base = s.filterDate(str(t0), str(start)).median()

        def flag(i, base=base):
            i = ee.Image(i)
            dvv, dvh = i.select("VV").subtract(base.select("VV")), i.select("VH").subtract(base.select("VH"))
            water = i.select("VV").lte(c["water_vv_db"]).And(i.select("VH").lte(c["water_vh_db"])).And(
                dvv.lte(-c["drop_db"]))
            up = dvv.gte(c["double_bounce_vv_db"]).And(dvv.gt(dvh))
            return ee.Image(1).where(up, 3).where(water, 2).updateMask(dvv.mask()).rename("c").toByte()

        f = s.filterDate(str(start), str(t1)).map(flag)
        layers += [f.map(lambda i: i.eq(2)).max().rename("w"), f.map(lambda i: i.eq(3)).max().rename("u")]
        used[f"{p.lower()}_{rel}"] = {"baseline_dates": int(nb), "event_dates": sorted(
            str(x) for x in set(d[d.date >= start].date))}
    if not layers:
        return None, {"orbits": {}}
    w = ee.ImageCollection(layers[0::2]).max()
    u = ee.ImageCollection(layers[1::2]).max()
    occ = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0)
    hit = w.Or(u)
    cls = (ee.Image(1).where(u, 3).where(w, 2).where(hit.And(occ.gte(c["seasonal_water_occurrence"])), 5)
           .where(occ.gte(c["permanent_water_occurrence"]), 4).updateMask(w.mask()).unmask(0).rename("class").toByte())
    return cls.clip(g), {"orbits": used}


def map_stats(cls, geom) -> dict:
    """Hectares per class, for all land and for cropland in ESA WorldCover 2021."""
    import ee

    crop = ee.ImageCollection("ESA/WorldCover/v200").first().eq(40)
    ha = ee.Image.pixelArea().divide(1e4)
    img = ha.addBands(ha.updateMask(crop)).addBands(cls)
    red = ee.Reducer.sum().repeat(2).group(groupField=2, groupName="c")
    r = with_retry(img.reduceRegion(red, sat.to_ee(geom), scale=10, crs="EPSG:32644", maxPixels=1e9).getInfo)
    return {CLASSES[int(x["c"])]: {"ha": round(x["sum"][0], 1), "cropland_ha": round(x["sum"][1], 1)}
            for x in r["groups"]}


def download_map(cls, geom) -> bytes:
    import requests

    url = with_retry(lambda: cls.getDownloadURL({"region": sat.to_ee(geom), "crs": "EPSG:32644", "scale": 10,
                                                 "format": "GEO_TIFF"}))

    def get():
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        return r.content

    data = with_retry(get)
    if data[:4] not in (b"II*\0", b"MM\0*"):
        raise RuntimeError("Earth Engine did not return a GeoTIFF")
    return data


def exposed_fraction(stats: dict) -> float | None:
    seen = sum(v["ha"] for k, v in stats.items() if k != "not_observed")
    hit = sum(stats.get(k, {"ha": 0})["ha"] for k in ("open_water_signal", "vv_increase_signal",
                                                      "signal_in_seasonal_water"))
    return round(hit / seen, 3) if seen else None


def pre_event(day: date) -> date:
    return day - timedelta(days=1)


def summarise_states(sc: list[dict]) -> dict:
    return dict(Counter(s["state"] for s in sc))
