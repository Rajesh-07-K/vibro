"""Satellite and rain series for many labelled fields at once.

Same collections, masks, index formulas, native grids, edge buffers and quality rules as the Phase 2 pipeline; only the
batching differs (reduceRegions over a cluster of fields instead of one field per call).
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import geopandas as gpd
import pandas as pd

from ..pipeline import config as pcfg
from ..pipeline import satellite as sat
from ..pipeline.indices import EXPRESSIONS, INDICES_10M, INDICES_20M, linear_to_db
from ..pipeline.retry import with_retry
from . import config

MAX_CLOUD = 90      # scenes above this are practically never usable; skipped to save requests
STACK = 10          # Sentinel-2 scenes per request
MAX_ROWS = 1200     # features per call: Earth Engine allows 5000, but small calls stay clear of its memory limits
CLUSTER_DEG = 0.25
WORKERS = 4         # run one extraction at a time: more parallel aggregations are refused


def _zones(g: gpd.GeoDataFrame, metres: float, pixel: float, min_pixels: int):
    utm = g.to_crs(g.estimate_utm_crs())
    inner = utm.buffer(-metres)
    small = inner.area < min_pixels * pixel**2
    return gpd.GeoSeries(inner.where(~small, utm.geometry), crs=utm.crs).to_crs(4326), small


def _fc(zones, uids):
    import ee

    return ee.FeatureCollection([ee.Feature(sat.to_ee(z), {"uid": u}) for z, u in zip(zones, uids, strict=True)])


def _s1(g):
    import ee

    cfg = pcfg.load()["satellite"]
    minpx = cfg["quality"]["min_valid_pixels_10m"]
    z, small = _zones(g, cfg["sentinel1"]["inner_buffer_m"], 10, minpx)
    fc = _fc(z, g.uid)
    reducer = ee.Reducer.mean().unweighted().combine(ee.Reducer.count(), sharedInputs=True)

    def f(img):
        proj = img.select("VV").projection()
        lin = ee.Image(10).pow(img.select(["VV", "VH"]).divide(10)).rename(["VV", "VH"])
        im = lin.addBands(ee.Image.constant(1).rename("all"))
        return im.reduceRegions(collection=fc, reducer=reducer, crs=proj).map(lambda x: ee.Feature(None, {
            "uid": x.get("uid"), "a": x.get("VV_mean"), "b": x.get("VH_mean"), "n": x.get("VH_count"),
            "e": x.get("all_count"), "scene": img.get("system:index"), "t": img.get("system:time_start"),
            "orbit": img.get("orbitProperties_pass"), "rel": img.get("relativeOrbitNumber_start")}))

    def row(p, flag):
        frac, flags = sat.quality(p.get("n") or 0, p.get("e") or 0, minpx)
        return {"source": "sentinel1_grd", "orbit_pass": p["orbit"], "relative_orbit": p["rel"],
                "vv_db": linear_to_db(p.get("a")), "vh_db": linear_to_db(p.get("b")), "valid_fraction": frac,
                "usable": not sat.BLOCKING & set(flags), "mixed": flag}

    col = sat.s1_collection()
    return col, f, row, dict(zip(g.uid, small, strict=True))


def _s2_cluster(g: gpd.GeoDataFrame, start: date, end: date) -> list[dict]:
    """Scenes of one tile share one grid, so they are stacked and reduced together: two aggregations per request."""
    import ee

    cfg = pcfg.load()["satellite"]
    q, s2 = cfg["quality"], cfg["sentinel2"]
    z10, small = _zones(g, s2["inner_buffer_10m"], 10, q["min_valid_pixels_10m"])
    z20, _ = _zones(g, s2["inner_buffer_20m"], 20, q["min_valid_pixels_20m"])
    f10, f20 = _fc(z10, g.uid), _fc(z20, g.uid)
    mixed = dict(zip(g.uid, small, strict=True))
    reducer = ee.Reducer.mean().unweighted().combine(ee.Reducer.count(), sharedInputs=True)
    col = (sat.s2_collection().filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", MAX_CLOUD))
           .linkCollection(ee.ImageCollection(s2["cloud_collection"]), ["cs_cdf"]))
    times = sat.list_scenes(col, g.geometry.union_all().envelope, start, end)
    tiles: dict[str, list[str]] = {}
    for i in sorted(times):
        tiles.setdefault(i.rsplit("_", 1)[1], []).append(i)
    merged: dict[tuple, dict] = {}
    for ids in tiles.values():
        for k in range(0, len(ids), STACK):
            part, s10, s20 = ids[k:k + STACK], [], []
            for j, scene in enumerate(part):
                img = ee.Image(col.filter(ee.Filter.eq("system:index", scene)).first())
                r10, r20 = sat.s2_prepare(img)
                b10 = {b: r10.select(b) for b in sat.REFLECTANCE_10M}
                b20 = {b: r20.select(b) for b in ("B8", "B8A", "B11")}
                s10 += [r10.expression(EXPRESSIONS[n], b10).rename(f"s{j}_{n}") for n in INDICES_10M]
                s20 += [r20.expression(EXPRESSIONS[n], b20).rename(f"s{j}_{n}") for n in INDICES_20M]
            first = ee.Image(col.filter(ee.Filter.eq("system:index", part[0])).first())
            for stack, fc, band in ((s10, f10, "B4"), (s20, f20, "B11")):
                im = ee.Image.cat([*stack, ee.Image.constant(1).rename("all")])
                red = im.reduceRegions(collection=fc, reducer=reducer, crs=first.select(band).projection()).map(
                    lambda x: ee.Feature(None, x.toDictionary()))
                for ft in with_retry(red.getInfo, attempts=6)["features"]:
                    p = ft["properties"]
                    for j, scene in enumerate(part):
                        d = merged.setdefault((p["uid"], scene), {})
                        for n in (INDICES_10M if band == "B4" else INDICES_20M):
                            d[n] = p.get(f"s{j}_{n}_mean")
                        if band == "B4":
                            d |= {"n": p.get(f"s{j}_ndvi_count") or 0, "e": p.get("all_count") or 0}
    out = []
    for (uid, scene), p in merged.items():
        if not p["n"]:  # outside this scene, or fully masked
            continue
        frac, flags = sat.quality(p["n"], p["e"], q["min_valid_pixels_10m"])
        out.append({"uid": uid, "scene_id": scene, "date": datetime.fromtimestamp(times[scene] / 1000, UTC).date(),
                    "source": "sentinel2_sr", "valid_fraction": frac, "usable": not sat.BLOCKING & set(flags),
                    "mixed": bool(mixed[uid]), **{n: p.get(n) for n in EXPRESSIONS}})
    return out


def _s1_cluster(g: gpd.GeoDataFrame, start: date, end: date) -> list[dict]:
    import ee

    col, f, row, small = _s1(g)
    ids = sorted(sat.list_scenes(col, g.geometry.union_all().envelope, start, end))
    per = max(1, min(sat.CHUNK, MAX_ROWS // len(g)))
    out = []
    for i in range(0, len(ids), per):
        fc = ee.FeatureCollection(col.filter(ee.Filter.inList("system:index", ids[i:i + per])).map(f)).flatten()
        for ft in with_retry(fc.getInfo, attempts=6)["features"]:
            p = ft["properties"]
            if p.get("n"):
                out.append({"uid": p["uid"], "scene_id": p["scene"],
                            "date": datetime.fromtimestamp(p["t"] / 1000, UTC).date(), **row(p, bool(small[p["uid"]]))})
    return out


def satellite(g: gpd.GeoDataFrame, start: date, end: date, source: str) -> pd.DataFrame:
    cells = (g.lon // CLUSTER_DEG).astype(int).astype(str) + "_" + (g.lat // CLUSTER_DEG).astype(int).astype(str)
    part = g.groupby(cells).cumcount() // 60
    groups = [d for _, d in g.groupby([cells, part])]
    fn = {"s1": _s1_cluster, "s2": _s2_cluster}[source]
    with ThreadPoolExecutor(WORKERS) as pool:
        rows = sum(pool.map(lambda d: fn(d, start, end), groups), [])
    return pd.DataFrame(rows)


def rain(g: gpd.GeoDataFrame, start: date, end: date) -> pd.DataFrame:
    """Daily ERA5-Land rain at every field's grid cell."""
    import ee

    name = pcfg.load()["era5_land"]["collection"]
    col = ee.ImageCollection(name).filterDate(str(start), str(end + timedelta(days=1))).select(
        "total_precipitation_sum")
    proj = col.first().projection()
    cell = (g.lon * 10).round().astype(int).astype(str) + "_" + (g.lat * 10).round().astype(int).astype(str)
    first = g[~cell.duplicated()]
    pts = ee.FeatureCollection([ee.Feature(ee.Geometry.Point([x, y]), {"cell": c}) for x, y, c in
                                zip(first.lon, first.lat, cell[first.index], strict=True)])
    img = col.toBands()
    got = with_retry(img.reduceRegions(collection=pts, reducer=ee.Reducer.first(), crs=proj).getInfo)["features"]
    recs = [{"cell": f["properties"]["cell"], "date": datetime.strptime(k[:8], "%Y%m%d").date(),
             "rainfall_mm": max(0.0, v * 1000)}
            for f in got for k, v in f["properties"].items() if k != "cell" and v is not None]
    return pd.DataFrame({"uid": g.uid, "cell": cell}).merge(pd.DataFrame(recs), on="cell").drop(columns="cell")


def extract_set(name: str, g: gpd.GeoDataFrame, force: bool = False) -> dict:
    """Cached per survey. The cache name carries the satellite settings and the label settings."""
    tag = f"{name}_{pcfg.satellite_config_id()[:8]}_{config.config_id('labels')[:8]}"
    out = config.OUT / "labels"
    out.mkdir(parents=True, exist_ok=True)
    start = date.fromisoformat(g.window_start.iloc[0])
    end = start + timedelta(days=config.load()["features"]["window_days"])
    info = {}
    for source, fn in (("s1", lambda: satellite(g, start, end, "s1")), ("s2", lambda: satellite(g, start, end, "s2")),
                       ("rain", lambda: rain(g, start, end))):
        path = out / f"{tag}_{source}.parquet"
        t = time.time()
        if force or not path.exists():
            df = fn()
            if df.empty:
                raise RuntimeError(f"{name}: no {source} data")
            df.to_parquet(path, index=False)
        df = pd.read_parquet(path)
        info[source] = {"rows": len(df), "fields": int(df.uid.nunique()), "seconds": round(time.time() - t)}
    g.to_parquet(out / f"{tag}_fields.parquet")
    return info


def load_set(name: str) -> tuple[gpd.GeoDataFrame, pd.DataFrame, pd.DataFrame]:
    tag = f"{name}_{pcfg.satellite_config_id()[:8]}_{config.config_id('labels')[:8]}"
    p = config.OUT / "labels"
    s1, s2, rn = (pd.read_parquet(p / f"{tag}_{x}.parquet") for x in ("s1", "s2", "rain"))
    return gpd.read_parquet(p / f"{tag}_fields.parquet"), pd.concat([s1, s2], ignore_index=True), rn
