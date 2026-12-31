"""Comparison pool: genuine satellite and weather series of experimental cropland squares across the delta.

The squares are drawn at random from ESA WorldCover cropland. They are not field boundaries, they are not known to be
paddy, and they are never registered as fields.
"""
from __future__ import annotations

import time
from datetime import date, datetime, timedelta

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import box

from ..geo import _project
from ..intelligence import config as icfg
from ..intelligence import extract
from ..pipeline import config as pcfg
from ..pipeline import satellite as sat
from ..pipeline.retry import with_retry
from . import config

ERA5 = {"total_precipitation_sum": "rainfall_mm", "temperature_2m": "temp_c",
        "surface_solar_radiation_downwards_sum": "radiation_mj"}


def _root():
    p = config.OUT / f"panel_{config.config_id('panel')[:8]}_{pcfg.satellite_config_id()[:8]}"
    p.mkdir(parents=True, exist_ok=True)
    return p


def window(season_year: str) -> tuple[date, date]:
    start = icfg.feature_start(config.load()["panel"]["season"], season_year)
    return start, start + timedelta(days=icfg.load()["features"]["window_days"])


def squares() -> gpd.GeoDataFrame:
    """The fixed random sample; drawn once and cached."""
    path = _root() / "squares.parquet"
    if path.exists():
        return gpd.read_parquet(path)
    import ee

    c, rows = config.load()["panel"], []
    crop = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map").eq(40)
    water = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0)
    dem = ee.ImageCollection(pcfg.load()["dem"]["collection"]).select("DEM").mosaic()
    img = crop.rename("crop").addBands(water.rename("water")).addBands(dem.rename("dem"))
    red = ee.Reducer.min().combine(ee.Reducer.mean(), sharedInputs=True)
    for z, (name, (lon, lat)) in enumerate(c["zones"].items()):
        rng, h, s = np.random.default_rng([c["seed"], z]), c["half_width_deg"], c["size_m"]
        cells = {}
        for x, y in zip(rng.uniform(lon - h, lon + h, c["candidates"]), rng.uniform(lat - h, lat + h, c["candidates"]),
                        strict=True):
            u = _project(box(x, y, x + 1e-6, y + 1e-6), 4326, 32644).centroid
            cells.setdefault((int(u.x // s), int(u.y // s)), None)
        utm = [box(i * s, j * s, (i + 1) * s, (j + 1) * s) for i, j in cells]
        geo = [_project(g, 32644, 4326) for g in utm]
        fc = ee.FeatureCollection([ee.Feature(sat.to_ee(g), {"i": i}) for i, g in enumerate(geo)])
        got = with_retry(img.reduceRegions(fc, red, 10).getInfo)["features"]
        kept = []
        for p in sorted((f["properties"] for f in got), key=lambda p: p["i"]):
            g = utm[p["i"]]
            if p.get("crop_min") != 1 or any(g.centroid.distance(k.centroid) < c["min_spacing_m"] for k in kept):
                continue
            kept.append(g)
            m = geo[p["i"]].centroid
            rows.append({"uid": f"EXP-{name.upper()}-{len(kept):02d}", "zone": name, "lon": m.x, "lat": m.y,
                         "elevation_m": p["dem_mean"], "water_occurrence": p["water_mean"], "geometry": geo[p["i"]]})
            if len(kept) == c["per_zone"]:
                break
    g = gpd.GeoDataFrame(rows, crs=4326)
    if g.uid.duplicated().any():
        raise RuntimeError("two squares share an identifier")
    g.to_parquet(path)
    return g


def weather(g: pd.DataFrame, start: date, end: date) -> pd.DataFrame:
    """Daily ERA5-Land values at each square's grid cell."""
    import ee

    col = ee.ImageCollection(pcfg.load()["era5_land"]["collection"]).filterDate(
        str(start), str(end + timedelta(days=1))).select(list(ERA5))
    proj = col.first().projection()
    cell = (g.lon * 10).round().astype(int).astype(str) + "_" + (g.lat * 10).round().astype(int).astype(str)
    first = g[~cell.duplicated()]
    pts = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([x, y]), {"cell": c}) for x, y, c in
                                zip(first.lon, first.lat, cell[first.index], strict=True)])
    recs: dict[tuple, dict] = {}
    for band, name in ERA5.items():
        got = with_retry(col.select(band).toBands().reduceRegions(
            collection=pts, reducer=ee.Reducer.first(), crs=proj).getInfo)["features"]
        for f in got:
            for k, v in f["properties"].items():
                if k != "cell" and v is not None:
                    v = max(0.0, v * 1000) if name == "rainfall_mm" else v - 273.15 if name == "temp_c" else v / 1e6
                    recs.setdefault((f["properties"]["cell"], datetime.strptime(k[:8], "%Y%m%d").date()), {})[name] = v
    df = pd.DataFrame([{"cell": c, "date": d, **v} for (c, d), v in recs.items()])
    return pd.DataFrame({"uid": g.uid, "cell": cell}).merge(df, on="cell").drop(columns="cell")


def extract_season(season_year: str) -> dict:
    """Same collections, masks and quality rules as Phases 2 and 3. Finished parts are cached."""
    g, (start, end), info = squares(), window(season_year), {}
    for source, fn in (("s1", lambda: extract.satellite(g, start, end, "s1")),
                       ("s2", lambda: extract.satellite(g, start, end, "s2")),
                       ("weather", lambda: weather(g, start, end))):
        path, t = _root() / f"{season_year}_{source}.parquet", time.time()
        if not path.exists():
            df = fn()
            if df.empty:
                raise RuntimeError(f"{season_year}: no {source} data")
            df.to_parquet(path, index=False)
        df = pd.read_parquet(path)
        info[source] = {"rows": len(df), "squares": int(df.uid.nunique()), "seconds": round(time.time() - t)}
    return info


def load_season(season_year: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    p = _root()
    s1, s2, w = (pd.read_parquet(p / f"{season_year}_{x}.parquet") for x in ("s1", "s2", "weather"))
    return pd.concat([s1, s2], ignore_index=True), w
