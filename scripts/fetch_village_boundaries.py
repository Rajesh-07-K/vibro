"""Extract Cauvery Delta revenue-village polygons from the open LGD/Bharatmaps layer.

Source layer: LGD / Bharatmaps Village_Boundary, republished by DataMeet contributors.
Only the needed row groups are read over HTTP; the subset is cached under data/raw.

    python scripts/fetch_village_boundaries.py               # fetch + cache the delta subset
    python scripts/fetch_village_boundaries.py --export      # write configured pilots to GeoJSON
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
URL = (
    "https://github.com/ramSeraph/indian_admin_boundaries/releases/download/"
    "villages/LGD_Villages.parquet"
)
OFFICIAL = "https://mapservice.gov.in/gismapservice/rest/services/BharatMapService/Village_Boundary/MapServer/0"
CACHE = ROOT / "data/raw/boundaries/lgd_villages_delta.gpkg"
CONFIG = ROOT / "configs/pilot_regions.json"
OUT = ROOT / "data/metadata/pilot_regions.geojson"
BBOX = (79.0, 10.2, 79.95, 11.5)  # lon/lat envelope of the delta districts
COLUMNS = ["stname", "dtname", "sdtname", "block_name", "gp_name", "vilname11", "vilcode11", "vil_lgd",
           "geometry", "bbox"]


def fetch() -> None:
    import fsspec
    import geopandas as gpd
    import pyarrow.compute as pc
    import pyarrow.parquet as pq
    from shapely import from_wkb

    parts = []
    with fsspec.filesystem("http").open(URL, block_size=8 * 2**20) as fh:
        pf = pq.ParquetFile(fh)
        geo = json.loads(pf.schema_arrow.metadata[b"geo"])
        crs = geo["columns"]["geometry"].get("crs") or "OGC:CRS84"
        for g in range(pf.num_row_groups):
            rg = pf.metadata.row_group(g)
            stats = {rg.column(c).path_in_schema: rg.column(c).statistics for c in range(rg.num_columns)}
            if stats["bbox.ymin"].min > BBOX[3] or stats["bbox.xmin"].min > BBOX[2]:
                continue  # row group cannot contain the delta
            if stats["bbox.ymax"].max < BBOX[1] or stats["bbox.xmax"].max < BBOX[0]:
                continue
            t = pf.read_row_group(g, columns=COLUMNS)
            b = t.column("bbox").combine_chunks()
            mask = pc.and_(
                pc.and_(pc.greater(b.field("xmin"), BBOX[0]), pc.less(b.field("xmax"), BBOX[2])),
                pc.and_(pc.greater(b.field("ymin"), BBOX[1]), pc.less(b.field("ymax"), BBOX[3])),
            )
            sub = t.filter(mask).drop_columns(["bbox"])
            if sub.num_rows:
                parts.append(sub.to_pandas())
            print(f"row group {g}: {sub.num_rows} villages", flush=True)
    import pandas as pd

    df = pd.concat(parts, ignore_index=True)
    gdf = gpd.GeoDataFrame(df.drop(columns="geometry"), geometry=from_wkb(df["geometry"]), crs=crs).to_crs(4326)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_file(CACHE, driver="GPKG", layer="villages")
    meta = {
        "source_name": "LGD / Bharatmaps village boundaries (DataMeet mirror)",
        "download_url": URL,
        "official_service": OFFICIAL,
        "licence": "CC0 1.0 as stated by the mirror; attribute DataMeet and LGD/Bharatmaps",
        "retrieved_at": datetime.now(UTC).isoformat(),
        "bbox_lonlat": BBOX,
        "features": len(gdf),
        "sha256": hashlib.sha256(CACHE.read_bytes()).hexdigest(),
    }
    CACHE.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"cached {len(gdf)} villages -> {CACHE}")


def export() -> None:
    import geopandas as gpd

    if not CACHE.exists():
        sys.exit("No cached boundaries. Run this script without --export first.")
    meta = json.loads(CACHE.with_suffix(".json").read_text(encoding="utf-8"))
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))["regions"]
    gdf = gpd.read_file(CACHE)
    gdf["vil_lgd"] = gdf["vil_lgd"].astype(str).str.replace(r"\.0$", "", regex=True)
    features = []
    for r in cfg:
        hit = gdf[gdf["vil_lgd"] == str(r["lgd_village_code"])]
        if len(hit) != 1:
            sys.exit(f"{r['code']}: LGD code {r['lgd_village_code']} matched {len(hit)} polygons, expected 1")
        row = hit.iloc[0]
        features.append(
            {
                "type": "Feature",
                "properties": {
                    "code": r["code"], "name": r.get("name", row["vilname11"]), "lgd_name": row["vilname11"],
                    "gram_panchayat": row["gp_name"], "block": row["block_name"], "status": r["status"],
                    "lgd_village_code": str(r["lgd_village_code"]), "subdistrict": row["sdtname"],
                    "district": row["dtname"], "source_name": meta["source_name"],
                    "source_url": meta["download_url"], "source_licence": meta["licence"],
                    "retrieved_at": meta["retrieved_at"],
                },
                "geometry": json.loads(gpd.GeoSeries([row.geometry], crs=4326).to_json())["features"][0]["geometry"],
            }
        )
    OUT.write_text(json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8")
    print(f"wrote {len(features)} regions -> {OUT}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--export", action="store_true")
    export() if ap.parse_args().export else fetch()
