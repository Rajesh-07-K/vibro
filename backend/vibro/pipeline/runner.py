"""Areas, incremental extraction and provenance. Each source commits on its own, so a re-run resumes."""
from __future__ import annotations

import json
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta

from geoalchemy2.shape import from_shape, to_shape
from shapely.geometry.base import BaseGeometry
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .. import geo
from ..models import (
    Area,
    AreaKind,
    PilotRegion,
    PipelineRun,
    ProcessingConfig,
    SatelliteObservation,
    WeatherObservation,
)
from ..registry import NotFound, RegistryError, get_field
from . import config, satellite, weather

SATELLITE: dict[str, Callable] = {"sentinel1_grd": satellite.sentinel1, "sentinel2_sr": satellite.sentinel2}
WEATHER: dict[str, Callable] = {"era5_land": weather.era5_land, "nasa_power": weather.nasa_power}
SOURCES = (*SATELLITE, *WEATHER)


def _region(s: Session, code: str) -> PilotRegion:
    r = s.scalar(select(PilotRegion).where(PilotRegion.code == code))
    if r is None:
        raise NotFound(f"region {code} not found")
    return r


def _save_area(s: Session, code: str, kind: AreaKind, region: PilotRegion, geom: BaseGeometry, **kw) -> Area:
    """Create, or return the existing area. A changed boundary is refused: old statistics would not match it."""
    row = s.scalar(select(Area).where(Area.code == code))
    if row is not None:
        if not to_shape(row.boundary).equals_exact(geom, 1e-9):
            raise RegistryError(f"the boundary of {code} changed after data was extracted for it; "
                                "its earlier observations describe the old boundary")
        return row
    row = Area(code=code, kind=kind, pilot_region_id=region.id, boundary=from_shape(geom, 4326),
               area_ha=round(geo.geodesic_area_ha(geom), 4), **kw)
    s.add(row)
    s.flush()
    return row


def add_test_area(s: Session, code: str, region_code: str, geometry: dict, notes: str) -> Area:
    if not code.startswith("TEST-"):
        raise RegistryError("test area codes must start with TEST-")
    region = _region(s, region_code)
    geom, _ = geo.to_multipolygon(geometry, 4326)
    if not to_shape(region.boundary).covers(geom):
        raise RegistryError(f"{code} is not inside {region_code}")
    return _save_area(s, code, AreaKind.test, region, geom, notes=notes)


def resolve_area(s: Session, *, area: str | None = None, field: str | None = None, region: str | None = None) -> Area:
    """Genuine fields always go through the registry, so withdrawn consent also blocks the pipeline."""
    if field:
        f = get_field(s, field)
        return _save_area(s, field, AreaKind.field, s.get(PilotRegion, f.pilot_region_id), to_shape(f.boundary),
                          field_id=f.id)
    if region:
        r = _region(s, region)
        return _save_area(s, region, AreaKind.region, r, to_shape(r.boundary))
    row = s.scalar(select(Area).where(Area.code == area))
    if row is None:
        raise NotFound(f"area {area} not found")
    if row.kind is AreaKind.field:
        get_field(s, row.code)
    return row


def save_config(s: Session) -> str:
    cid = config.satellite_config_id()
    s.execute(insert(ProcessingConfig).values(id=cid, config=config.load()["satellite"]).on_conflict_do_nothing())
    return cid


def start_run(s: Session, area: Area, parameters: dict) -> PipelineRun:
    run = PipelineRun(area_id=area.id, config_id=save_config(s), parameters=parameters)
    s.add(run)
    s.flush()
    return run


def store_satellite(s: Session, run: PipelineRun, rows: list[dict]) -> int:
    if not rows:
        return 0
    vals = [r | {"area_id": run.area_id, "run_id": run.id, "config_id": run.config_id} for r in rows]
    q = insert(SatelliteObservation).values(vals).on_conflict_do_nothing(
        index_elements=["area_id", "source", "scene_id", "config_id"]).returning(SatelliteObservation.id)
    return len(s.scalars(q).all())


def store_weather(s: Session, run: PipelineRun, rows: list[dict]) -> int:
    """Complete days are never overwritten. Days stored with gaps are refreshed; empty days are not stored."""
    rows = [r for r in rows if any(r.get(k) is not None for k in weather.FIELDS)]
    if not rows:
        return 0
    blank = dict.fromkeys(weather.FIELDS)
    vals = [blank | r | {"area_id": run.area_id, "run_id": run.id} for r in rows]
    q = insert(WeatherObservation).values(vals)
    q = q.on_conflict_do_update(
        index_elements=["area_id", "source", "observed_on"],
        set_={k: q.excluded[k] for k in (*weather.FIELDS, "quality_flags", "details", "run_id")},
        where=func.jsonb_array_length(WeatherObservation.quality_flags) > 0,
    ).returning(WeatherObservation.id)
    return len(s.scalars(q).all())


def _missing_days(s: Session, area: Area, source: str, start: date, end: date) -> list[date]:
    have = set(s.scalars(select(WeatherObservation.observed_on).where(
        WeatherObservation.area_id == area.id, WeatherObservation.source == source,
        WeatherObservation.observed_on.between(start, end),
        func.jsonb_array_length(WeatherObservation.quality_flags) == 0)))
    days = (start + timedelta(days=i) for i in range((end - start).days + 1))
    return [d for d in days if d not in have]


def _plan(s: Session, area: Area, config_id: str, source: str, geom, start: date, end: date) -> Callable:
    """Decide what is still missing. The returned call only uses the network, so it can run in a thread."""
    if source in SATELLITE:
        known = set(s.scalars(select(SatelliteObservation.scene_id).where(
            SatelliteObservation.area_id == area.id, SatelliteObservation.source == source,
            SatelliteObservation.config_id == config_id)))
        return lambda: SATELLITE[source](geom, start, end, known)
    todo = _missing_days(s, area, source, start, end)
    return (lambda: WEATHER[source](geom, todo[0], todo[-1])) if todo else (lambda: [])


def _store(s: Session, area: Area, run: PipelineRun, source: str, rows: list[dict], start: date, end: date) -> dict:
    if source in SATELLITE:
        return {"retrieved": len(rows), "stored": store_satellite(s, run, rows)}
    stored = store_weather(s, run, rows)
    return {"retrieved": len(rows), "stored": stored, "missing_days": len(_missing_days(s, area, source, start, end))}


def run_area(s: Session, area: Area, start: date, end: date, sources=SOURCES) -> PipelineRun:
    if unknown := set(sources) - set(SOURCES):
        raise ValueError(f"unknown sources: {sorted(unknown)}")
    end = min(end, date.today())
    if start > end:
        raise ValueError("the start date must not be after the end date or today")
    run = start_run(s, area, {"start": str(start), "end": str(end), "sources": list(sources)})
    s.commit()
    results, geom = {}, to_shape(area.boundary)
    fetch = {x: _plan(s, area, run.config_id, x, geom, start, end) for x in sources}
    if area.terrain is None:
        fetch = {"terrain": lambda: satellite.terrain(geom)} | fetch
    with ThreadPoolExecutor(4) as pool:
        futures = {k: pool.submit(fn) for k, fn in fetch.items()}
    for name, future in futures.items():
        try:
            got = future.result()
            if name == "terrain":
                area.terrain, results[name] = got, {"pixels": got["pixels"]}
            else:
                results[name] = _store(s, area, run, name, got, start, end)
            s.commit()
        except Exception as e:  # one failing source must not lose the others; the failure is recorded
            s.rollback()
            results[name] = {"error": f"{type(e).__name__}: {e}"[:500]}
    failed = [k for k, v in results.items() if "error" in v]
    run.results = json.loads(json.dumps(results))
    run.status = "completed" if not failed else "failed" if len(failed) == len(results) else "partial"
    run.finished_at = datetime.now(UTC)
    s.commit()
    return run
