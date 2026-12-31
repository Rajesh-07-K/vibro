"""Fingerprints, exposure results and models in the database. Results are versioned, never overwritten."""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, date, timedelta

import pandas as pd
from geoalchemy2.shape import to_shape
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..config import ROOT
from ..models import (
    Area,
    AreaKind,
    CropSeason,
    DatasetVersion,
    Fingerprint,
    FloodEvent,
    FloodExposure,
    ModelVersion,
    Observation,
    SatelliteObservation,
    VerificationStatus,
    WeatherObservation,
)
from ..pipeline import config as pcfg
from ..pipeline import dataset
from ..registry import NotFound, RegistryError
from . import config, crop, features, flood, stages, stress

SAT = ["scene_id", "source", "orbit_pass", "relative_orbit", "ndvi", "evi", "ndwi", "lswi", "vv_db", "vh_db",
       "valid_fraction", "usable"]
MODEL = "paddy_classifier"
STALE_DAYS = 24  # a curve that ends this long before as_of no longer describes the field


def digest(content: dict) -> str:
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def observations(s: Session, area: Area, start: date, end: date) -> pd.DataFrame:
    o = SatelliteObservation
    day = func.date(func.timezone("UTC", o.acquired_at))
    rows = s.scalars(select(o).where(o.area_id == area.id, o.config_id == pcfg.satellite_config_id(),
                                     day.between(start, end)).order_by(o.acquired_at, o.scene_id))
    df = pd.DataFrame([{"date": r.acquired_at.astimezone(UTC).date(), **{c: getattr(r, c) for c in SAT}} for r in rows],
                      columns=["date", *SAT])
    num = ["ndvi", "evi", "ndwi", "lswi", "vv_db", "vh_db"]
    df[num] = df[num].astype(float)
    return df


def weather(s: Session, area: Area, start: date, end: date) -> dict[str, pd.DataFrame]:
    w = WeatherObservation
    rows = s.execute(select(w.source, w.observed_on, w.rainfall_mm, w.temp_mean_c).where(
        w.area_id == area.id, w.observed_on.between(start, end)).order_by(w.observed_on)).all()
    df = pd.DataFrame(rows, columns=["source", "date", "rainfall_mm", "temp_mean_c"])
    return {k: d.drop(columns="source") for k, d in df.groupby("source")}


def selected_model(s: Session) -> ModelVersion | None:
    return s.scalar(select(ModelVersion).where(ModelVersion.name == MODEL, ModelVersion.selected))


def _declared(s: Session, area: Area, season: str, season_year: str) -> CropSeason | None:
    if area.kind is not AreaKind.field:
        return None
    return s.scalar(select(CropSeason).where(CropSeason.field_id == area.field_id, CropSeason.season == season,
                                             CropSeason.season_year == season_year))


def _shift(season_year: str, by: int) -> str:
    y = int(season_year[:4]) + by
    return f"{y}-{(y + 1) % 100:02d}"


def _past(s, area, season, season_year, elapsed: int, model) -> tuple[list[dict], list[dict]]:
    """Earlier seasons of the same field: raw series for comparison, and one summary line each."""
    raw, lines = [], []
    n = config.load()["features"]["window_days"]
    for by in range(-1, -11, -1):
        sy = _shift(season_year, by)
        st = config.feature_start(season, sy)
        en = st + timedelta(days=n)
        df = observations(s, area, st, en)
        if df.empty:
            continue
        w = weather(s, area, st, en)
        f = features.compute(df, w.get("era5_land"), st, en)
        p = stages.planting(df, st, en)
        raw.append({"label": sy, "df": df, "planting": p["estimate"], "year": int(sy[:4]),
                    "current_year": int(season_year[:4])})
        lines.append({"season_year": sy, "planting_window": [str(p["from"]), str(p["to"])] if p["estimate"] else None,
                      "crop": crop.predict(*model, f)["class"] if model else None,
                      **_num(f, ["ndvi_max", "ndvi_t_peak", "ndvi_rate", "evi_max", "vh_rise", "rain_total", "n_s1",
                                 "n_s2", "optical_gap_days"])})
    return raw, lines


def _num(f: dict, keys) -> dict:
    return {k: None if pd.isna(f[k]) else round(float(f[k]), 4) for k in keys}


def _peers(s, area, season, season_year, start, as_of) -> list[dict]:
    q = select(Area).where(Area.pilot_region_id == area.pilot_region_id, Area.kind == area.kind, Area.id != area.id)
    if area.kind is AreaKind.region:
        return []
    out = []
    for a in s.scalars(q):
        if a.kind is AreaKind.field:
            from ..registry import get_field

            try:
                get_field(s, a.code)  # withdrawn consent also removes a field from comparisons
            except RegistryError:
                continue
        df = observations(s, a, start, as_of)
        out.append({"label": a.code, "df": df, "planting": stages.planting(df, start, as_of)["estimate"]})
    return out


def build(s: Session, area: Area, season: str, season_year: str, as_of: date) -> tuple[dict, dict]:
    """Fingerprint content and its indexed columns. Reads nothing dated after `as_of`."""
    start = config.feature_start(season, season_year)
    if not start < as_of <= date.today():
        raise ValueError(f"as_of must be after {start} and not in the future")
    end = start + timedelta(days=config.load()["features"]["window_days"])
    if as_of > end:
        raise ValueError(f"the {season} {season_year} window ends on {end}")
    df, wx = observations(s, area, start, as_of), weather(s, area, start, as_of)
    if df.empty:
        raise ValueError(f"no satellite observations stored for {area.code} from {start} to {as_of}; run the pipeline")
    mv = selected_model(s)
    model = crop.load(ROOT / mv.path, mv.sha256) if mv else None
    f = features.compute(df, wx.get("era5_land"), start, as_of)
    declared = _declared(s, area, season, season_year)
    cls = crop.predict(*model, f) if model else {"class": "insufficient_evidence", "reasons": ["no_trained_model"]}
    known_paddy = declared is not None and declared.crop.lower() == "paddy"
    p = stages.planting(df, start, as_of, declared.planting_date if declared else None)
    st = stages.stage(p, as_of)
    is_paddy = known_paddy or cls["class"] == "paddy"
    past, lines = _past(s, area, season, season_year, (as_of - start).days, model)
    condition = stress.assess(df, as_of, p["estimate"], past, _peers(s, area, season, season_year, start, as_of))
    o, r = features.optical(df), features.radar(df)
    last = {k: (as_of - d.date.iloc[-1]).days if len(d) else None for k, d in (("optical", o), ("radar", r))}
    flags = [f"{k}_last_seen_{v}_days_before" for k, v in last.items() if v is not None and v > STALE_DAYS]
    flags += [f"no_{k}_observations" for k, v in last.items() if v is None]
    if f["optical_gap_days"] > pcfg.load()["max_gap_days"]["sentinel2_sr"]:
        flags.append(f"optical_gap_{int(f['optical_gap_days'])}_days")
    if p["estimate"] and "field_record" not in p["basis"]:
        rain = flood.rain_support(wx, p["from"], p["to"])["heavy"]
        if rain in ("yes", "disputed"):  # a flood followed by recovery looks like transplanting followed by growth
            flags.append("heavy_rain_in_planting_window_flood_and_transplanting_look_alike")
    if area.kind is AreaKind.test:
        flags.append("test_geometry_not_a_genuine_field")
    env = {k: {"rain_total_mm": round(float(w.rainfall_mm.sum()), 1),
               "days_with_rain_value": int(w.rainfall_mm.count()),
               "temp_mean_c": None if w.temp_mean_c.isna().all() else round(float(w.temp_mean_c.mean()), 1)}
           for k, w in wx.items()}
    veg = [k for k in f if k.startswith(features.OPTICAL) or k == "ndwi_max"]
    rad = [k for k in f if k.startswith(("vh_", "vv_", "ratio_"))]
    content = {
        "schema": 1, "area": {"code": area.code, "kind": area.kind.value, "area_ha": area.area_ha},
        "season": season, "season_year": season_year, "window_start": str(start), "as_of": str(as_of),
        "crop": cls | {"declared": declared.crop if declared else None},
        "planting": {"estimate": str(p["estimate"]) if p["estimate"] else None,
                     "from": str(p["from"]) if p["from"] else None, "to": str(p["to"]) if p["to"] else None,
                     "basis": [b if isinstance(b, str) else b["source"] for b in p["basis"]], "reason": p["reason"]},
        "growth_stage": st | {"applies": is_paddy, "expected_dates": stages.stage_dates(p)},
        "curve": {"optical": [{"date": str(x.date), **_num(x._asdict(), ["ndvi", "evi", "lswi"])}
                              for x in o.itertuples()],
                  "radar_orbit": f"{r.orbit_pass.iloc[0]}_{int(r.relative_orbit.iloc[0])}" if len(r) else None,
                  "radar": [{"date": str(x.date), **_num(x._asdict(), ["vv_db", "vh_db"])} for x in r.itertuples()]},
        "history": lines, "vegetation": _num(f, veg), "radar": _num(f, rad),
        "environment": env | {"terrain": area.terrain},
        "pre_event_condition": condition,
        "quality": _num(f, features.QUALITY) | {"days_since_last": last, "flags": flags},
        "provenance": {"satellite_config": pcfg.satellite_config_id(),
                       "rules_config": config.config_id("features", "stages", "stress"),
                       "model": {"name": mv.name, "version": mv.version, "sha256": mv.sha256} if mv else None},
        "limits": "Growth stage and thresholds are not validated. Anomalies are not damage and have no assigned cause.",
    }
    unknown = "not_applicable" if cls["class"] == "non_paddy" else "insufficient_evidence"
    stage_col = st["stage"] if is_paddy else unknown
    cols = {"crop_class": cls["class"], "growth_stage": stage_col, "planting_from": p["from"], "planting_to": p["to"],
            "condition": condition["condition"], "model_version_id": mv.id if mv else None}
    return json.loads(json.dumps(content)), cols


def store_fingerprint(s: Session, area: Area, season: str, season_year: str, as_of: date,
                      event: FloodEvent | None = None) -> Fingerprint:
    """Same content keeps its version. A fingerprint frozen for an event ends the day before the event begins."""
    if event is not None:
        as_of = flood.pre_event(event.period_start)
    content, cols = build(s, area, season, season_year, as_of)
    sha, fp = digest(content), Fingerprint
    where = (fp.area_id == area.id, fp.season == season, fp.season_year == season_year, fp.as_of == as_of)
    eid = event.id if event else None
    same = s.scalar(select(fp).where(*where, fp.sha256 == sha, fp.frozen_for_event_id.is_not_distinct_from(eid)))
    if same:
        return same
    v = (s.scalar(select(func.max(fp.version)).where(*where)) or 0) + 1
    row = Fingerprint(area_id=area.id, season=season, season_year=season_year, as_of=as_of, version=v,
                      frozen_for_event_id=eid, content=content, sha256=sha, **cols)
    s.add(row)
    s.flush()
    return row


def event_by_code(s: Session, code: str) -> FloodEvent:
    e = s.scalar(select(FloodEvent).where(FloodEvent.code == code))
    if e is None:
        raise NotFound(f"event {code} not found")
    return e


def season_of(day: date) -> tuple[str, str]:
    """The season whose observation window contains the day (samba first: it is the season most at risk)."""
    for season in ("samba", "kuruvai", "navarai", "thaladi"):
        for y in (day.year, day.year - 1):
            sy = f"{y}-{(y + 1) % 100:02d}"
            st = config.feature_start(season, sy)
            if st < day <= st + timedelta(days=config.load()["features"]["window_days"]):
                return season, sy
    raise ValueError(f"no season window contains {day}")


def _measured_depths(s: Session, area: Area, e: FloodEvent) -> list[tuple[float, float]]:
    if area.kind is not AreaKind.field:
        return []
    o = Observation
    return [(a, b) for a, b in s.execute(select(o.flood_depth_min_cm, o.flood_depth_max_cm).where(
        o.field_id == area.field_id, o.observed_on.between(e.period_start, e.period_end + timedelta(days=30)),
        o.verification_status == VerificationStatus.verified, o.is_synthetic.is_(False),
        o.flood_depth_min_cm.is_not(None), o.flood_depth_max_cm.is_not(None)))]


def assess_exposure(s: Session, area: Area, event: FloodEvent, context: dict | None, pixel_stats: dict | None = None,
                    ) -> FloodExposure:
    c = config.load()["flood"]
    fp = store_fingerprint(s, area, *season_of(event.period_start), event.period_start, event)
    a = event.period_start - timedelta(days=c["baseline_days"])
    b = event.period_end + timedelta(days=c["dry_pass_search_days"])
    sc, notes = flood.scenes(observations(s, area, a, b), event.period_start, event.period_end)
    rain = flood.rain_support(weather(s, area, a, b), event.period_start, event.period_end)
    gs = fp.content["growth_stage"]
    st = gs if gs["applies"] else {"stage": "insufficient_evidence", "candidates": {}, "dat_range": None}
    fraction = flood.exposed_fraction(pixel_stats) if pixel_stats else None
    status, confidence, why = flood.classify(sc, rain, st, context, fraction)
    states = {x["state"] for x in sc if x["phase"] == "event"}
    dur = flood.duration(sc)
    dep = flood.depth(states, st, _measured_depths(s, area, event))
    judged = [x for x in sc if x["phase"] == "event"]
    ev = {"scenes": [x | {"date": str(x["date"])} for x in sc], "states": flood.summarise_states(judged),
          "notes": notes, "rain": rain, "growth_stage": st, "context": context, "reasons": why, "duration": dur,
          "depth": dep, "pixels": {"classes": pixel_stats, "exposed_fraction": fraction} if pixel_stats else None,
          "event_status": event.status.value, "fingerprint_sha256": fp.sha256,
          "limits": "Uncalibrated rules. Exposure is not damage. Water between passes is not seen."}
    ev = json.loads(json.dumps(ev))
    cid = config.config_id("flood", "stages")
    sha, x = digest(ev | {"config": cid}), FloodExposure
    old = s.scalar(select(x).where(x.area_id == area.id, x.event_id == event.id, x.sha256 == sha))
    if old:
        return old
    v = (s.scalar(select(func.max(x.version)).where(x.area_id == area.id, x.event_id == event.id)) or 0) + 1
    row = FloodExposure(area_id=area.id, event_id=event.id, fingerprint_id=fp.id, version=v, status=status,
                        confidence=confidence, duration_min_days=dur["min_days"], duration_max_days=dur["max_days"],
                        depth_min_cm=dep["min_cm"], depth_max_cm=dep["max_cm"], evidence=ev, config_id=cid, sha256=sha)
    s.add(row)
    s.flush()
    return row


def store_map(s: Session, area: Area, event: FloodEvent, data: bytes, stats: dict, meta: dict) -> DatasetVersion:
    sha = hashlib.sha256(data).hexdigest()
    name = f"{area.code}/exposure/{event.code}"
    same, version = dataset.next_version(s, name, sha)
    path = config.OUT / "maps" / f"{area.code}_{event.code}_v{same.version if same else version}.tif"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return same or dataset.register(s, area, name, path, sha, version, None, {
        "format": "GeoTIFF", "classes": flood.CLASSES, "stats": stats, "rules_config": config.config_id("flood"),
        "limits": "radar signal at overpass times, uncalibrated; not a damage map"} | meta)


def geometry(area: Area):
    return to_shape(area.boundary)
