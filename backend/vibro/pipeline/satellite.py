"""Earth Engine extraction. Every statistic is computed on the source image's own grid."""
from __future__ import annotations

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

import geopandas as gpd
from pyproj import CRS
from shapely.geometry import mapping
from shapely.geometry.base import BaseGeometry

from ..config import get_settings
from ..geo import _project
from . import config
from .indices import EXPRESSIONS, INDICES_10M, INDICES_20M, linear_to_db
from .retry import with_retry

CHUNK = 25
REFLECTANCE_10M, REFLECTANCE_20M = ["B2", "B3", "B4", "B8"], ["B8A", "B11", "B12"]


def init() -> None:
    import ee

    with_retry(lambda: ee.Initialize(project=get_settings().ee_project))
    ee.data.setDeadline(120_000)


def to_ee(geom: BaseGeometry):
    import ee

    g = json.loads(json.dumps(mapping(geom)))
    return ee.Geometry(g) if geom.geom_type == "Point" else ee.Geometry(g, None, False)


def inner(geom: BaseGeometry, metres: float) -> BaseGeometry | None:
    """Shrink a WGS84 polygon so that any pixel whose centre remains inside lies wholly inside the field.

    That needs half a pixel diagonal: 7.1 m for 10 m pixels, 14.2 m for 20 m pixels.
    """
    utm = CRS.from_epsg(32644)
    out = _project(_project(geom, 4326, utm).buffer(-metres), utm, 4326)
    return None if out.is_empty else out


def _zone(geom, metres: float, pixel: float, min_pixels: int):
    """Inner zone, or the full polygon (flagged) when the field is too small to drop its edge pixels."""
    z = inner(geom, metres)
    if z is not None:
        area = gpd.GeoSeries([z], crs=4326).to_crs(32644).area.iloc[0]
        if area >= min_pixels * pixel**2:
            return z, []
    return geom, ["mixed_boundary_pixels"]


def list_scenes(collection, geom, start: date, end: date) -> dict[str, int]:
    """scene id -> acquisition time (ms). `end` is inclusive."""
    import ee

    c = collection.filterBounds(to_ee(geom)).filterDate(str(start), str(end + timedelta(days=1)))
    r = with_retry(lambda: ee.Dictionary({"id": c.aggregate_array("system:index"),
                                          "t": c.aggregate_array("system:time_start")}).getInfo())
    return dict(zip(r["id"], r["t"], strict=True))


def _run(collection, ids: list[str], fn) -> list[dict]:
    import ee

    def fetch(part: list[str]) -> list[dict]:
        fc = ee.FeatureCollection(collection.filter(ee.Filter.inList("system:index", part)).map(fn))
        return [f["properties"] for f in with_retry(fc.getInfo)["features"]]

    with ThreadPoolExecutor(3) as pool:
        out = sum(pool.map(fetch, [ids[i:i + CHUNK] for i in range(0, len(ids), CHUNK)]), [])
    if len(out) != len(ids):
        raise RuntimeError(f"Earth Engine returned {len(out)} of {len(ids)} scenes")
    return out


def quality(valid: int, expected: int, min_pixels: int) -> tuple[float, list[str]]:
    q = config.load()["satellite"]["quality"]
    frac = valid / expected if expected else 0.0
    if valid == 0:
        return 0.0, ["no_valid_pixels"]
    flags = []
    if frac < q["min_valid_fraction"]:
        flags.append("low_valid_fraction")
    if valid < min_pixels:
        flags.append("too_few_pixels")
    return round(frac, 4), flags


BLOCKING = {"no_valid_pixels", "low_valid_fraction", "too_few_pixels"}


def _base(p: dict, source: str) -> dict:
    return {"source": source, "scene_id": p["scene_id"],
            "acquired_at": datetime.fromtimestamp(p["time"] / 1000, UTC)}


# --- Sentinel-1 --------------------------------------------------------------

def s1_collection():
    import ee

    cfg = config.load()["satellite"]["sentinel1"]
    return (ee.ImageCollection(cfg["collection"]).filter(ee.Filter.eq("instrumentMode", "IW"))
            .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
            .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VH")))


def sentinel1(geom: BaseGeometry, start: date, end: date, skip: set[str]) -> list[dict]:
    import ee

    cfg = config.load()["satellite"]
    minpx = cfg["quality"]["min_valid_pixels_10m"]
    zone, zflags = _zone(geom, cfg["sentinel1"]["inner_buffer_m"], 10, minpx)
    col, g = s1_collection(), to_ee(zone)
    reducer = ee.Reducer.mean().unweighted().combine(ee.Reducer.count(), sharedInputs=True)

    def f(img):
        proj = img.select("VV").projection()
        linear = ee.Image(10).pow(img.select(["VV", "VH"]).divide(10)).rename(["VV", "VH"])
        im = linear.addBands(img.select("angle").resample("bilinear")).addBands(ee.Image.constant(1).rename("all"))
        st = im.reduceRegion(reducer=reducer, geometry=g, crs=proj, maxPixels=1e9)
        return ee.Feature(None, st).set({
            "scene_id": img.get("system:index"), "time": img.get("system:time_start"),
            "orbit_pass": img.get("orbitProperties_pass"), "rel": img.get("relativeOrbitNumber_start"),
            "platform": img.get("platform_number"), "crs": proj.crs(),
            "ipf": img.get("GRD_Post_Processing_software_version"),
        })

    ids = [i for i in list_scenes(col, geom, start, end) if i not in skip]
    rows = []
    for p in _run(col, ids, f):
        valid, expected = min(p.get("VV_count") or 0, p.get("VH_count") or 0), p.get("all_count") or 0
        frac, flags = quality(valid, expected, minpx)
        flags = zflags + flags
        rows.append(_base(p, "sentinel1_grd") | {
            "orbit_pass": p.get("orbit_pass"), "relative_orbit": p.get("rel"), "platform": f"S1{p.get('platform')}",
            "vv_db": linear_to_db(p.get("VV_mean")), "vh_db": linear_to_db(p.get("VH_mean")),
            "incidence_angle_deg": p.get("angle_mean"), "valid_pixels": valid, "expected_pixels": expected,
            "valid_fraction": frac, "usable": not BLOCKING & set(flags), "quality_flags": flags,
            "details": {"dataset": cfg["sentinel1"]["collection"], "crs": p.get("crs"), "pixel_m": 10,
                        "averaging": "linear power", "processor": p.get("ipf")},
        })
    return rows


# --- Sentinel-2 --------------------------------------------------------------

def s2_collection():
    import ee

    cfg = config.load()["satellite"]["sentinel2"]
    return ee.ImageCollection(cfg["collection"])


def s2_prepare(img):
    """Masked reflectance on both native grids: (10 m bands, 20 m bands plus B8 averaged to 20 m)."""
    import ee

    cfg = config.load()["satellite"]["sentinel2"]
    scl = img.select("SCL")
    clear = scl.remap(cfg["masked_scl_classes"], [0] * len(cfg["masked_scl_classes"]), 1).And(
        img.select("cs_cdf").gte(cfg["min_clear_score"]))
    p20 = img.select("B11").projection()
    raw10, raw20 = img.select(REFLECTANCE_10M), img.select(REFLECTANCE_20M)
    b8_20 = raw10.select("B8").reduceResolution(ee.Reducer.mean(), maxPixels=16).reproject(p20)
    r10 = raw10.updateMask(clear.And(raw10.reduce(ee.Reducer.min()).gt(0))).divide(10_000)
    r20 = raw20.addBands(b8_20).updateMask(clear.And(raw20.reduce(ee.Reducer.min()).gt(0))).divide(10_000)
    return r10, r20


def sentinel2(geom: BaseGeometry, start: date, end: date, skip: set[str]) -> list[dict]:
    import ee

    cfg = config.load()["satellite"]
    q, s2 = cfg["quality"], cfg["sentinel2"]
    z10, f10 = _zone(geom, s2["inner_buffer_10m"], 10, q["min_valid_pixels_10m"])
    z20, f20 = _zone(geom, s2["inner_buffer_20m"], 20, q["min_valid_pixels_20m"])
    g10, g20 = to_ee(z10), to_ee(z20)
    base = s2_collection()
    linked = base.linkCollection(ee.ImageCollection(s2["cloud_collection"]), ["cs_cdf"])
    reducer = ee.Reducer.mean().unweighted().combine(ee.Reducer.count(), sharedInputs=True)
    one = ee.Image.constant(1).rename("all")

    def f(img):
        r10, r20 = s2_prepare(img)
        i10 = ee.Image.cat([r10.expression(EXPRESSIONS[n], {b: r10.select(b) for b in REFLECTANCE_10M}).rename(n)
                            for n in INDICES_10M])
        b20 = {b: r20.select(b) for b in ("B8", "B8A", "B11")}
        i20 = ee.Image.cat([r20.expression(EXPRESSIONS[n], b20).rename(n) for n in INDICES_20M])
        a = i10.addBands(r10).addBands(one).addBands(img.select("cs_cdf")).reduceRegion(
            reducer=reducer, geometry=g10, crs=img.select("B4").projection(), maxPixels=1e9)
        b = i20.addBands(r20.select(REFLECTANCE_20M)).addBands(one).reduceRegion(
            reducer=reducer, geometry=g20, crs=img.select("B11").projection(), maxPixels=1e9)
        b = b.rename(b.keys(), b.keys().map(lambda k: ee.String("m20_").cat(k)))
        return ee.Feature(None, a.combine(b)).set({
            "scene_id": img.get("system:index"), "time": img.get("system:time_start"),
            "platform": img.get("SPACECRAFT_NAME"), "rel": img.get("SENSING_ORBIT_NUMBER"),
            "baseline": img.get("PROCESSING_BASELINE"), "cloud": img.get("CLOUDY_PIXEL_PERCENTAGE"),
            "crs": img.select("B4").projection().crs(),
        })

    ids = [i for i in list_scenes(base, geom, start, end) if i not in skip]
    rows = []
    for p in _run(linked, ids, f):
        v10, e10 = p.get("ndvi_count") or 0, p.get("all_count") or 0
        v20, e20 = p.get("m20_ndmi_count") or 0, p.get("m20_all_count") or 0
        frac, flags = quality(v10, e10, q["min_valid_pixels_10m"])
        frac20, flags20 = quality(v20, e20, q["min_valid_pixels_20m"])
        flags = sorted(set(f10 + flags) | {f"{x}_20m" for x in f20 + flags20})
        if not p.get("cs_cdf_count"):
            flags.append("cloud_score_missing")
        rows.append(_base(p, "sentinel2_sr") | {
            "platform": p.get("platform"), "relative_orbit": p.get("rel"),
            **{n: p.get(f"{n}_mean") for n in INDICES_10M}, **{n: p.get(f"m20_{n}_mean") for n in INDICES_20M},
            "valid_pixels": v10, "expected_pixels": e10, "valid_fraction": frac,
            "usable": not BLOCKING & set(flags), "quality_flags": flags,
            "details": {
                "dataset": s2["collection"], "crs": p.get("crs"), "pixel_m": {"ndvi,evi,ndwi": 10, "ndmi,lswi": 20},
                "valid_pixels_20m": v20, "expected_pixels_20m": e20, "valid_fraction_20m": frac20,
                "scene_cloud_percent": p.get("cloud"), "processing_baseline": p.get("baseline"),
                "reflectance": {b: p.get(f"{b}_mean") for b in REFLECTANCE_10M}
                | {b: p.get(f"m20_{b}_mean") for b in REFLECTANCE_20M},
            },
        })
    return rows


# --- terrain -----------------------------------------------------------------

def terrain(geom: BaseGeometry) -> dict:
    import ee

    name = config.load()["dem"]["collection"]
    g = to_ee(geom)
    col = ee.ImageCollection(name).filterBounds(g).select("DEM")
    proj = col.first().projection()
    red = (ee.Reducer.mean().unweighted().combine(ee.Reducer.minMax(), sharedInputs=True)
           .combine(ee.Reducer.stdDev().unweighted(), sharedInputs=True).combine(ee.Reducer.count(), sharedInputs=True))
    r = with_retry(col.mosaic().setDefaultProjection(proj).reduceRegion(
        reducer=red, geometry=g, crs=proj, maxPixels=1e9).getInfo)
    n = r.get("DEM_count") or 0
    return {"elevation_mean_m": r.get("DEM_mean"), "elevation_min_m": r.get("DEM_min"),
            "elevation_max_m": r.get("DEM_max"), "elevation_std_m": r.get("DEM_stdDev"), "pixels": n,
            "dataset": name, "pixel_m": 30, "quality_flags": ["surface_model_not_ground"]
            + (["too_few_pixels"] if n < 4 else [])}


# --- clipped raster ----------------------------------------------------------

def download_raster(geom: BaseGeometry, source: str, scene_id: str) -> bytes:
    """Clipped GeoTIFF on the native 10 m grid (no resampling of 10 m bands)."""
    import ee
    import requests

    if source == "sentinel1_grd":
        img = ee.Image(s1_collection().filter(ee.Filter.eq("system:index", scene_id)).first()).select(["VV", "VH"])
        ref = img.select("VV")
    else:
        cloud = config.load()["satellite"]["sentinel2"]["cloud_collection"]
        full = ee.Image(s2_collection().filter(ee.Filter.eq("system:index", scene_id))
                        .linkCollection(ee.ImageCollection(cloud), ["cs_cdf"]).first())
        img, ref = s2_prepare(full)[0], full.select("B4")
    proj = with_retry(ref.projection().getInfo)
    g = to_ee(geom)
    url = with_retry(lambda: img.toFloat().clip(g).getDownloadURL(
        {"region": g, "crs": proj["crs"], "crs_transform": proj["transform"], "format": "GEO_TIFF"}))

    def get() -> bytes:
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        return r.content

    data = with_retry(get)
    if data[:4] not in (b"II*\0", b"MM\0*"):
        raise RuntimeError("Earth Engine did not return a GeoTIFF")
    return data
