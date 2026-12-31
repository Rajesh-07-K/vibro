"""Verified crop labels from openly licensed field surveys, reduced to paddy / non_paddy.

Left out on purpose: mixed or intercropped fields, unknown crops, rain-fed upland rice (rice, but not flooded paddy),
and labels made by image interpretation. VIBRO test areas are never read here.
"""
from __future__ import annotations

import hashlib
import io
import zipfile
from collections import Counter, defaultdict

import geopandas as gpd
import numpy as np
import pandas as pd
from PIL import Image
from shapely import box, union_all

from . import config

ZENODO = "https://zenodo.org/api/records/{}/files/{}/content"
AFN = "https://data.source.coop/radiantearth/"
AFN_PREFIX = "agrifieldnet-competition/train_labels/"
SOURCES = {
    "FAO-WAPOR.zip": {"record": 7593734, "sha256": None, "licence": "CC-BY-4.0",
                      "citation": "FAO WaPOR 2022, field data Sri Lanka 2021; WorldCereal, doi:10.5281/zenodo.7593734"},
    "JECAM-CIRAD.zip": {"record": 7593734, "sha256": None, "licence": "CC-BY-4.0",
                        "citation": "Jolivot et al. 2021, JECAM; WorldCereal, doi:10.5281/zenodo.7593734"},
    "WorldCereal_ReferenceData_2023_Asia_Version_20260105.zip": {
        "record": 18769612, "sha256": None, "licence": "CC-BY-4.0",
        "citation": "Degerickx 2023, VITO campaign Indonesia; WorldCereal, doi:10.5281/zenodo.18769612"},
    "agrifieldnet": {"licence": "CC-BY-4.0",
                     "citation": "Radiant Earth Foundation & IDinsight 2022, doi:10.34911/rdnt.wu92p1"},
}
AFN_CLASSES = {1: "wheat", 2: "mustard", 3: "lentil", 4: "fallow", 5: "green pea", 6: "sugarcane", 8: "garlic",
               9: "maize", 13: "gram", 14: "coriander", 15: "potato", 16: "berseem", 36: "rice"}
COLS = ["sample_id", "label", "crop", "geometry"]


def fetch() -> dict[str, str]:
    """Download what is missing. Returns the SHA-256 of every archive."""
    import re
    from concurrent.futures import ThreadPoolExecutor

    import requests

    def get(url, path, **kw):
        r = requests.get(url, timeout=120, **kw)
        r.raise_for_status()
        path.write_bytes(r.content)

    config.RAW.mkdir(parents=True, exist_ok=True)
    out = {}
    for name, m in SOURCES.items():
        path = config.RAW / name
        if name != "agrifieldnet":
            if not path.exists():
                get(ZENODO.format(m["record"], name), path)
            out[name] = hashlib.sha256(path.read_bytes()).hexdigest()
            continue
        path.mkdir(exist_ok=True)
        if not any(path.iterdir()):
            keys, token = [], None
            while True:
                q = {"list-type": 2, "prefix": AFN_PREFIX, "max-keys": 1000} | (
                    {"continuation-token": token} if token else {})
                r = requests.get(AFN, params=q, timeout=60)
                r.raise_for_status()
                keys += re.findall(r"<Key>([^<]+\.tif)</Key>", r.text)
                t = re.search(r"<NextContinuationToken>([^<]+)<", r.text)
                if not t:
                    break
                token = t[1]
            with ThreadPoolExecutor(12) as pool:
                list(pool.map(lambda k, d=path: get(AFN + k, d / k.rsplit("/", 1)[1]), keys))
        h = hashlib.sha256()
        for f in sorted(path.glob("*.tif")):
            h.update(f.name.encode() + f.read_bytes())
        out[name] = h.hexdigest()
    return out


def _wapor(g):
    lc, ct = g.LC.fillna(0).astype(int), g.CT.fillna(0).astype(int)
    paddy = ct == 1300  # "Paddy" in the original survey
    other = ~paddy & (((lc == 11) & (ct != 0)) | lc.isin([12, 13, 20, 30, 50, 60, 70]))
    crop = "lc" + lc.astype(str) + "_ct" + ct.astype(str)
    return pd.DataFrame({"sample_id": g.sampleID, "crop": crop.mask(paddy, "paddy")}), paddy, other


def _jecam(g):
    crop = g.CropType1.fillna(g.LandCover)
    clean = (g.Intercrop != 1) & (g.DataSource == 0)
    paddy = clean & (crop == "Rice") & (g.IRR.astype(str) == "200")
    other = clean & (crop != "Rice") & (g.CropType2.fillna("") != "Rice") & (g.LandCover != "Wetland")
    return pd.DataFrame({"sample_id": g.sampleID, "crop": crop}), paddy, other


def _vito(g):
    when = pd.to_datetime(g.valid_time)
    ok = (when >= "2023-08-01") & (when <= "2023-10-31") & (g.extract >= 0)
    paddy = g.CT_ori == "Rice"
    return pd.DataFrame({"sample_id": g.sample_id, "crop": g.CT_ori}), ok & paddy, ok & ~paddy


def _agrifieldnet() -> gpd.GeoDataFrame:
    px, crop, crs = defaultdict(list), defaultdict(Counter), {}
    for p in sorted((config.RAW / "agrifieldnet").glob("*_field_ids.tif")):
        im = Image.open(p)
        ids, lab = np.asarray(im), np.asarray(Image.open(str(p).replace("_field_ids", "")))
        (sx, sy, _), (_, _, _, x0, y0, _) = im.tag_v2[33550], im.tag_v2[33922]
        zone = im.tag_v2[34737].split("UTM zone ")[1][:3]
        for r, c in np.argwhere(ids > 0):
            k = int(ids[r, c])
            crs[k] = 32600 + int(zone[:2])
            crop[k][int(lab[r, c])] += 1
            px[k].append(box(x0 + c * sx, y0 - (r + 1) * sy, x0 + (c + 1) * sx, y0 - r * sy))
    rows = [{"sample_id": f"AFN-{k}", "crop": AFN_CLASSES[crop[k].most_common(1)[0][0]], "epsg": crs[k],
             "geometry": union_all(v)} for k, v in px.items() if len(crop[k]) == 1]
    df = pd.DataFrame(rows)
    parts = [gpd.GeoDataFrame(d, crs=e).to_crs(4326) for e, d in df.groupby("epsg")]
    return pd.concat(parts, ignore_index=True)


def _read(spec: dict) -> gpd.GeoDataFrame:
    if spec["file"] == "agrifieldnet":
        g = _agrifieldnet()
        g["label"] = np.where(g.crop == "rice", "paddy", "non_paddy")
        return g
    path = config.RAW / spec["file"]
    if "vito" in spec["layer"]:
        inner = zipfile.ZipFile(io.BytesIO(zipfile.ZipFile(path).read(spec["layer"].lower().replace(
            "vito-campaign", "vitocampaign") + ".zip")))
        g, fn = gpd.read_parquet(io.BytesIO(inner.read(spec["layer"] + ".geoparquet"))), _vito
    else:
        g = gpd.read_file(f"zip://{path}!{spec['layer']}.shp")
        fn = _jecam if "JECAM" in spec["layer"] else _wapor
    meta, paddy, other = fn(g)
    label = np.select([paddy, other], ["paddy", "non_paddy"], default="")
    out = gpd.GeoDataFrame(meta.assign(label=label), geometry=g.geometry.values, crs=g.crs)
    return out[out.label != ""].to_crs(4326)


def load_set(name: str) -> tuple[gpd.GeoDataFrame, dict]:
    """Balanced, size-filtered samples of one survey, and an account of what was dropped."""
    cfg = config.load()["labels"]
    spec = cfg["sets"][name]
    g = _read(spec)
    n0 = g.label.value_counts().to_dict()
    g["geometry"] = g.geometry.make_valid().force_2d()
    g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])].drop_duplicates("sample_id").copy()
    g["area_ha"] = g.to_crs(6933).area / 1e4  # equal-area projection
    lo = max(cfg["min_area_ha"], cfg["min_pixels"] / 100)
    g = g[g.area_ha.between(lo, cfg["max_area_ha"])]
    rng = np.random.default_rng(cfg["seed"])
    keep = []
    for _, d in g.groupby("label"):
        # Round-robin over crops, so that one dominant crop does not define the class.
        order = d.iloc[rng.permutation(len(d))].copy()
        order["turn"] = order.groupby("crop").cumcount()
        keep.append(order.sort_values("turn", kind="stable").head(cfg["max_per_class"]))
    g = pd.concat(keep).drop(columns="turn").sort_values("sample_id").reset_index(drop=True)
    pt = g.geometry.representative_point()
    b = config.load()["crop_model"]["block_deg"]
    g = g.assign(set=name, country=spec["country"], window_start=spec["window"], lon=pt.x, lat=pt.y,
                 block=[f"{spec['country']}_{int(np.floor(x / b))}_{int(np.floor(y / b))}"
                        for x, y in zip(pt.x, pt.y, strict=True)])
    g["uid"] = name + "/" + g.sample_id.astype(str)
    cols = ["uid", "set", "country", "window_start", "block", "label", "crop", "area_ha", "lon", "lat", "geometry"]
    return g[cols], {"available": n0, "used": g.label.value_counts().to_dict(), "blocks": int(g.block.nunique()),
         "crops": g.crop.value_counts().head(12).to_dict(), "licence": SOURCES[spec["file"]]["licence"],
         "citation": SOURCES[spec["file"]]["citation"]}
