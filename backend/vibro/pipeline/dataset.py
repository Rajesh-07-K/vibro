"""Chronological series per area and season, with versioned files. Nothing is interpolated or gap-filled."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, date
from pathlib import Path

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import ROOT
from ..models import Area, DatasetVersion, SatelliteObservation, WeatherObservation
from . import config, weather

OUT = ROOT / "data/processed"
SAT = ["source", "scene_id", "acquired_at", "platform", "orbit_pass", "relative_orbit", "ndvi", "evi", "ndwi", "ndmi",
       "lswi", "vv_db", "vh_db", "incidence_angle_deg", "valid_pixels", "expected_pixels", "valid_fraction", "usable",
       "quality_flags", "details", "run_id"]
WX = [*weather.FIELDS, "quality_flags"]


def _frame(rows, cols) -> pd.DataFrame:
    return pd.DataFrame([{c: getattr(r, c) for c in cols} for r in rows], columns=cols)


def drop_repeated_passes(sat: pd.DataFrame) -> pd.DataFrame:
    """Neighbouring tiles or slices of one overpass see the same field once: keep the most complete view."""
    if sat.empty:
        return sat
    order = sat.sort_values(["valid_fraction", "expected_pixels", "scene_id"], ascending=[False, False, True])
    return order.drop_duplicates(["source", "date", "platform", "relative_orbit"])


def season_series(s: Session, area: Area, start: date, end: date) -> pd.DataFrame:
    """One row per satellite acquisition, and one row for every day without any."""
    cid = config.satellite_config_id()
    so, wo = SatelliteObservation, WeatherObservation
    day = func.date(func.timezone("UTC", so.acquired_at))
    sat = _frame(s.scalars(select(so).where(so.area_id == area.id, so.config_id == cid, day.between(start, end))), SAT)
    sat["date"] = [t.astimezone(UTC).date() for t in sat["acquired_at"]]
    sat = drop_repeated_passes(sat).rename(columns={"source": "satellite_source", "details": "satellite_provenance"})
    df = pd.DataFrame({"date": pd.date_range(start, end).date}).merge(sat, on="date", how="left")
    names = list(s.scalars(select(wo.source).where(wo.area_id == area.id).distinct().order_by(wo.source)))
    for name in names:
        w = _frame(s.scalars(select(wo).where(wo.area_id == area.id, wo.source == name,
                                              wo.observed_on.between(start, end))), ["observed_on", *WX])
        w = w.rename(columns={"observed_on": "date"} | {c: f"{name}_{c}" for c in WX})
        df = df.merge(w.dropna(axis=1, how="all") if len(w) else w, on="date", how="left")
    df.insert(0, "area_code", area.code)
    df.insert(1, "area_kind", area.kind.value)
    df["elevation_m"] = (area.terrain or {}).get("elevation_mean_m")
    df["processing_config"] = cid
    return df.sort_values(["date", "acquired_at"], na_position="last", ignore_index=True)


def summarise(df: pd.DataFrame, start: date, end: date) -> dict:
    out = {"satellite": {}, "weather": {}, "flags": []}
    for src, limit in config.load()["max_gap_days"].items():
        d = df[df.satellite_source == src]
        good = sorted(set(d[d.usable.eq(True)].date))
        # Season edges count: no data in the first weeks is a gap too.
        edges = [start, *good, end]
        gap, a, b = max((y - x).days for x, y in zip(edges, edges[1:], strict=False)), None, None
        for x, y in zip(edges, edges[1:], strict=False):
            if (y - x).days == gap:
                a, b = x, y
                break
        out["satellite"][src] = {"acquisitions": len(d), "usable": int(d.usable.eq(True).sum()),
                                 "longest_gap_days": gap, "gap_from": str(a), "gap_to": str(b)}
        if gap > limit:
            out["flags"].append(f"{src}:gap_{gap}_days")
    daily = df.drop_duplicates("date")
    for c in [c for c in df if c.endswith("_rainfall_mm")]:
        name, n = c.removesuffix("_rainfall_mm"), int(daily[c].isna().sum())
        out["weather"][name] = {"days": len(daily), "missing_rainfall_days": n,
                                "total_rainfall_mm": round(float(daily[c].sum()), 1)}
        if n:
            out["flags"].append(f"{name}:missing_{n}_days")
    return out


def _json_text(v):
    return json.dumps(v, sort_keys=True, ensure_ascii=False) if isinstance(v, (list, dict)) else None


def register(s: Session, area: Area, name: str, path: Path, sha: str, version: int, rows: int | None,
             details: dict) -> DatasetVersion:
    v = DatasetVersion(area_id=area.id, config_id=config.satellite_config_id(), name=name, version=version, sha256=sha,
                       path=path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path),
                       row_count=rows, details=details)
    s.add(v)
    s.flush()
    return v


def next_version(s: Session, name: str, sha: str) -> tuple[DatasetVersion | None, int]:
    same = s.scalar(select(DatasetVersion).where(DatasetVersion.name == name, DatasetVersion.sha256 == sha))
    top = s.scalar(select(func.max(DatasetVersion.version)).where(DatasetVersion.name == name)) or 0
    return same, top + 1


def export_season(s: Session, area: Area, start: date, end: date, label: str, out: Path = OUT) -> DatasetVersion:
    """Write Parquet plus a JSON summary. Identical content keeps its existing version."""
    df = season_series(s, area, start, end)
    summary = summarise(df, start, end)
    for c in [c for c in df if c.endswith("quality_flags") or c == "satellite_provenance"]:
        df[c] = df[c].map(_json_text)
    df["run_id"] = df["run_id"].map(lambda v: None if pd.isna(v) else str(v))
    df["acquired_at"] = pd.to_datetime(df["acquired_at"], utc=True)
    df["usable"] = df["usable"].astype("boolean")
    for c in ("relative_orbit", "valid_pixels", "expected_pixels"):
        df[c] = df[c].astype("Int64")
    sha = hashlib.sha256(df.to_csv(index=False).encode()).hexdigest()  # content, not file bytes
    name = f"{area.code}/{label}"
    same, version = next_version(s, name, sha)
    path = out / area.code / f"{label}_v{same.version if same else version}.parquet"
    if same is None or not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(path, index=False)
        meta = {"name": name, "version": same.version if same else version, "content_sha256": sha,
                "window": [str(start), str(end)], "area_kind": area.kind.value, "area_ha": area.area_ha,
                "terrain": area.terrain, "processing_config": config.load()["satellite"], "summary": summary}
        path.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return same or register(s, area, name, path, sha, version, len(df), summary | {"window": [str(start), str(end)]})


def export_raster(s: Session, area: Area, obs: SatelliteObservation, data: bytes, out: Path = OUT) -> DatasetVersion:
    sha = hashlib.sha256(data).hexdigest()
    name = f"{area.code}/{obs.scene_id}"
    same, version = next_version(s, name, sha)
    path = out / area.code / "rasters" / f"{obs.scene_id}_v{same.version if same else version}.tif"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    bands = ["VV dB", "VH dB"] if obs.source == "sentinel1_grd" else ["B2", "B3", "B4", "B8"]
    return same or register(s, area, name, path, sha, version, None, {
        "format": "GeoTIFF", "bands": bands, "acquired_at": obs.acquired_at.isoformat(), "source": obs.source})
