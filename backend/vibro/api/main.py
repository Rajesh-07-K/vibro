"""REST API. Interactive docs at /docs."""
from __future__ import annotations

import io
import uuid
from datetime import date
from typing import Annotated

import geopandas as gpd
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from .. import groundtruth as gt
from .. import registry as reg
from ..config import get_settings
from ..db import database_status, get_engine, get_session
from ..models import (
    Area,
    AreaKind,
    CounterfactualPoint,
    CounterfactualRun,
    CropSeason,
    Experiment,
    Fingerprint,
    FloodEvent,
    FloodExposure,
    ModelVersion,
    Observation,
    PilotRegion,
    VerificationStatus,
)
from ..schemas import (
    ConsentIn,
    ConsentOut,
    CorrectionIn,
    CropSeasonIn,
    CropSeasonOut,
    DataSourceIn,
    EvidenceOut,
    ExposureIn,
    ExposureOut,
    FieldIn,
    FieldOut,
    FieldPage,
    ImportReport,
    RegionDecision,
    RegionOut,
    VerificationIn,
)
from ..security import Caller, require

MAX_UPLOAD = 20 * 2**20
Db = Annotated[Session, Depends(get_session)]
Viewer = Annotated[Caller, Depends(require("viewer"))]
Editor = Annotated[Caller, Depends(require("editor"))]
Admin = Annotated[Caller, Depends(require("admin"))]

app = FastAPI(title="VIBRO AI", version="0.1.0",
              description="Field registry, ground truth, crop fingerprints and flood exposure")
app.add_middleware(CORSMiddleware, allow_origins=get_settings().cors_origins, allow_methods=["*"],
                   allow_headers=["X-API-Key", "Content-Type"])


@app.exception_handler(reg.RegistryError)
def _registry_error(_: Request, e: reg.RegistryError):
    return JSONResponse({"detail": str(e)}, status_code=e.status)


@app.exception_handler(OperationalError)
def _db_down(_: Request, e: OperationalError):
    return JSONResponse({"detail": "database unavailable"}, status_code=503)


async def _read(f: UploadFile, limit: int = MAX_UPLOAD) -> bytes:
    data = await f.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, f"file exceeds {limit // 2**20} MB")
    return data


def _source(source_name: Annotated[str, Form()], source_type: Annotated[str, Form()],
            source_notes: Annotated[str | None, Form()] = None) -> DataSourceIn:
    try:
        return DataSourceIn(name=source_name, source_type=source_type, notes=source_notes)
    except ValidationError as e:
        raise HTTPException(422, reg.explain(e)) from e


Source = Annotated[DataSourceIn, Depends(_source)]


@app.get("/health", tags=["system"])
def health():
    return {"status": "ok"}


@app.get("/health/db", tags=["system"])
def health_db():
    st = database_status(get_engine())
    return {"status": "ok" if st["postgis"] != "NOT INSTALLED" else "degraded", "postgis": st["postgis"]}


@app.get("/pilot-regions", tags=["registry"])
def regions(s: Db, _: Viewer) -> list[RegionOut]:
    return [reg.region_out(s, r) for r in s.scalars(select(PilotRegion).order_by(PilotRegion.code))]


@app.post("/pilot-regions/{code}/decision", tags=["registry"])
def decide(code: str, d: RegionDecision, s: Db, _: Admin) -> RegionOut:
    return reg.region_out(s, reg.decide_region(s, code, d.status, d.decided_by))


@app.post("/consents", status_code=201, tags=["governance"])
def add_consent(c: ConsentIn, s: Db, _: Editor) -> ConsentOut:
    return ConsentOut.model_validate(reg.record_consent(s, c), from_attributes=True)


@app.post("/consents/{consent_id}/withdraw", tags=["governance"])
def withdraw(consent_id: uuid.UUID, s: Db, _: Editor, withdrawn_on: date | None = None) -> ConsentOut:
    return ConsentOut.model_validate(reg.withdraw_consent(s, consent_id, withdrawn_on or date.today()))


@app.get("/retention-due", tags=["governance"])
def retention(s: Db, _: Admin) -> list[dict]:
    return gt.retention_due(s)


@app.post("/fields", status_code=201, tags=["registry"])
def add_field(f: FieldIn, s: Db, _: Editor) -> FieldOut:
    return reg.field_out(s, reg.register_field(s, f), full=True)


@app.get("/fields", tags=["registry"])
def fields(
    s: Db, caller: Viewer, region: str | None = None, village: str | None = None,
    status: VerificationStatus | None = None,
    bbox: Annotated[str | None, Query(description="lon_min,lat_min,lon_max,lat_max (editors only)")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 50, offset: Annotated[int, Query(ge=0)] = 0,
) -> FieldPage:
    box = None
    if bbox:
        if not caller.at_least("editor"):
            raise HTTPException(403, "bbox search reveals exact locations: editor role required")
        try:
            box = tuple(float(x) for x in bbox.split(","))
            assert len(box) == 4 and box[0] < box[2] and box[1] < box[3]
        except (ValueError, AssertionError) as e:
            raise HTTPException(422, "bbox must be lon_min,lat_min,lon_max,lat_max") from e
    total, rows = reg.list_fields(s, region=region, village=village, status=status, bbox=box, limit=limit,
                                  offset=offset)
    return FieldPage(total=total, items=[reg.field_out(s, r, caller.at_least("editor")) for r in rows])


@app.get("/fields/{code}", tags=["registry"])
def field(code: str, s: Db, caller: Viewer) -> FieldOut:
    return reg.field_out(s, reg.get_field(s, code), caller.at_least("editor"))


@app.post("/fields/{code}/corrections", tags=["governance"])
def correct(code: str, c: CorrectionIn, s: Db, _: Editor) -> FieldOut:
    return reg.field_out(s, reg.correct_field(s, code, c), full=True)


@app.post("/fields/{code}/seasons", status_code=201, tags=["registry"])
def add_season(code: str, c: CropSeasonIn, s: Db, _: Editor) -> CropSeasonOut:
    f = reg.get_field(s, code)
    if c.planting_date and c.harvest_date and c.harvest_date <= c.planting_date:
        raise reg.RegistryError("harvest_date must be after planting_date")
    if s.scalar(select(CropSeason.id).where(CropSeason.field_id == f.id, CropSeason.season == c.season,
                                            CropSeason.season_year == c.season_year)):
        raise reg.Conflict("this season is already recorded for the field")
    row = CropSeason(field_id=f.id, **c.model_dump())
    s.add(row)
    s.flush()
    return CropSeasonOut.model_validate(row)


@app.post("/imports/fields", tags=["imports"])
async def import_fields(s: Db, _: Editor, source: Source, file: Annotated[UploadFile, File()],
                        dry_run: Annotated[bool, Form()] = True) -> ImportReport:
    if not (file.filename or "").lower().endswith((".geojson", ".json", ".gpkg")):
        raise reg.RegistryError("use a .geojson or .gpkg file")
    try:
        gdf = gpd.read_file(io.BytesIO(await _read(file)))
    except HTTPException:
        raise
    except Exception as e:  # the GDAL drivers raise many types
        raise reg.RegistryError("the file could not be read as GeoJSON or GeoPackage") from e
    return reg.import_fields(s, gdf, source, dry_run)


@app.post("/imports/observations", tags=["imports"])
async def import_observations(s: Db, _: Editor, source: Source, file: Annotated[UploadFile, File()],
                              dry_run: Annotated[bool, Form()] = True) -> ImportReport:
    df = gt.read_table(io.BytesIO(await _read(file)), file.filename or "")
    return gt.import_observations(s, df, source, dry_run)


@app.get("/fields/{code}/observations", tags=["ground truth"])
def observations(code: str, s: Db, _: Viewer) -> list[dict]:
    f = reg.get_field(s, code)
    rows = s.scalars(select(Observation).where(Observation.field_id == f.id).order_by(Observation.observed_on))
    return [{"id": o.id, "observed_on": o.observed_on, "condition": o.condition, "growth_stage": o.growth_stage,
             "damage_percent": o.damage_percent, "recovery_percent": o.recovery_percent,
             "verification_status": o.verification_status, "is_synthetic": o.is_synthetic} for o in rows]


@app.get("/flood-events", tags=["ground truth"])
def events(s: Db, _: Viewer) -> list[dict]:
    rows = s.scalars(select(FloodEvent).order_by(FloodEvent.period_start))
    return [{"code": e.code, "name": e.name, "period_start": e.period_start, "period_end": e.period_end,
             "status": e.status, "summary": e.summary, "sources": e.sources, "event_type": e.event_type,
             "details": e.details} for e in rows]


@app.post("/observations/{observation_id}/verification", tags=["ground truth"])
def verify(observation_id: uuid.UUID, v: VerificationIn, s: Db, _: Admin) -> dict:
    o = gt.verify_observation(s, observation_id, v.status, v.verified_by, v.reason)
    return {"id": o.id, "verification_status": o.verification_status}


@app.put("/fields/{code}/exposure", tags=["ground truth"])
def exposure(code: str, x: ExposureIn, s: Db, _: Admin) -> ExposureOut:
    """Record whether this one field is a treatment or control for an event. Never applies to a village."""
    row = gt.set_exposure(s, code, x)
    return ExposureOut(field_code=code, event_code=x.event_code, role=row.role, observation_id=row.observation_id,
                       basis=row.basis, verified_by=row.verified_by)


@app.post("/observations/{observation_id}/evidence", status_code=201, tags=["ground truth"])
async def add_evidence(observation_id: uuid.UUID, s: Db, _: Editor, file: Annotated[UploadFile, File()],
                       uploaded_by: Annotated[str, Form(min_length=2, max_length=120)]) -> EvidenceOut:
    row, warnings = gt.store_evidence(s, observation_id, await _read(file, gt.MAX_EVIDENCE_BYTES), uploaded_by)
    return EvidenceOut(id=row.id, sha256=row.sha256, media_type=row.media_type, size_bytes=row.size_bytes,
                       distance_to_field_m=row.distance_to_field_m, warnings=warnings)


@app.get("/evidence/{evidence_id}", tags=["ground truth"])
def evidence(evidence_id: uuid.UUID, s: Db, _: Editor) -> Response:
    row, data = gt.load_evidence(s, evidence_id)
    return Response(data, media_type=row.media_type,
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


# --- crop fingerprints and flood exposure (read only; scripts/intelligence.py creates them) ---

def _area(s: Session, code: str) -> Area:
    row = s.scalar(select(Area).where(Area.code == code))
    if row is None:
        raise reg.NotFound(f"area {code} not found")
    if row.kind is AreaKind.field:
        reg.get_field(s, code)  # withdrawn consent also hides derived results
    return row


def _fingerprint(code: str, f: Fingerprint, full: bool = False) -> dict:
    out = {"id": f.id, "area_code": code, "season": f.season, "season_year": f.season_year, "as_of": f.as_of,
           "version": f.version, "frozen": f.frozen_for_event_id is not None, "crop_class": f.crop_class,
           "growth_stage": f.growth_stage, "planting_from": f.planting_from, "planting_to": f.planting_to,
           "condition": f.condition, "quality_flags": f.content["quality"]["flags"], "sha256": f.sha256}
    return out | ({"content": f.content} if full else {})


@app.get("/areas/{code}/fingerprints", tags=["intelligence"])
def fingerprints(code: str, s: Db, _: Viewer) -> list[dict]:
    a = _area(s, code)
    rows = s.scalars(select(Fingerprint).where(Fingerprint.area_id == a.id)
                     .order_by(Fingerprint.as_of.desc(), Fingerprint.version.desc()))
    return [_fingerprint(code, f) for f in rows]


@app.get("/fingerprints/{fingerprint_id}", tags=["intelligence"])
def fingerprint(fingerprint_id: uuid.UUID, s: Db, _: Viewer) -> dict:
    f = s.get(Fingerprint, fingerprint_id)
    if f is None:
        raise reg.NotFound("fingerprint not found")
    code = s.get(Area, f.area_id).code
    _area(s, code)
    return _fingerprint(code, f, full=True)


@app.get("/areas/{code}/flood-exposure", tags=["intelligence"])
def flood_exposure(code: str, s: Db, _: Viewer, event: str | None = None) -> list[dict]:
    """Radar evidence of water, not of damage. Newest version first."""
    a = _area(s, code)
    q = select(FloodExposure, FloodEvent.code).join(FloodEvent, FloodEvent.id == FloodExposure.event_id).where(
        FloodExposure.area_id == a.id).order_by(FloodEvent.period_start.desc(), FloodExposure.version.desc())
    return [{"area_code": code, "event_code": e, "version": x.version, "status": x.status, "confidence": x.confidence,
             "duration_days": [x.duration_min_days, x.duration_max_days], "depth_cm": [x.depth_min_cm, x.depth_max_cm],
             "fingerprint_id": x.fingerprint_id, "evidence": x.evidence}
            for x, e in s.execute(q.where(FloodEvent.code == event) if event else q)]


@app.get("/models", tags=["intelligence"])
def models(s: Db, _: Viewer) -> list[dict]:
    rows = s.scalars(select(ModelVersion).order_by(ModelVersion.name, ModelVersion.version.desc()))
    return [{"name": m.name, "version": m.version, "selected": m.selected, "kind": m.details["run_name"],
             "limits": m.details.get("limits"), "training": m.details.get("training"), "metrics": m.metrics,
             "dataset_sha256": m.dataset_sha256, "sha256": m.sha256, "created_at": m.created_at} for m in rows]


def _run(code: str, event: str, r: CounterfactualRun) -> dict:
    return {"id": r.id, "area_code": code, "event_code": event, "version": r.version, "method": r.method,
            "verdict": r.verdict, "answer": r.content["decision"]["answer"], "reasons": r.reasons,
            "recommendation": r.content["decision"]["recommendation"], "pre_existing_deficit": r.pre_existing,
            "total_deficit_after_event": r.total_after_event, "attributed_deficit": r.attributed,
            "attributed_interval_90": [r.attributed_lower, r.attributed_upper], "unexplained_deficit": r.unexplained,
            "recovered_share": r.recovered_share, "note": r.content["decision"]["note"], "created_at": r.created_at}


@app.get("/areas/{code}/counterfactuals", tags=["counterfactual"])
def counterfactuals(code: str, s: Db, _: Viewer, event: str | None = None) -> list[dict]:
    """Experimental vegetation deficits, newest version first. Not damage, yield loss or compensation."""
    a = _area(s, code)
    q = select(CounterfactualRun, FloodEvent.code).join(FloodEvent, FloodEvent.id == CounterfactualRun.event_id).where(
        CounterfactualRun.area_id == a.id).order_by(FloodEvent.period_start.desc(), CounterfactualRun.version.desc())
    return [_run(code, e, r) for r, e in s.execute(q.where(FloodEvent.code == event) if event else q)]


@app.get("/counterfactuals/{run_id}", tags=["counterfactual"])
def counterfactual(run_id: uuid.UUID, s: Db, _: Viewer) -> dict:
    """One run with its curves: observed, expected without the event, 90% interval, and every method."""
    r = s.get(CounterfactualRun, run_id)
    if r is None:
        raise reg.NotFound("counterfactual run not found")
    code = s.get(Area, r.area_id).code
    _area(s, code)
    p = CounterfactualPoint
    points = s.scalars(select(p).where(p.run_id == r.id).order_by(p.period))
    cols = ("period", "starts_on", "observed", "observed_error", "expected", "lower", "upper", "reference", "methods")
    return _run(code, s.get(FloodEvent, r.event_id).code, r) | {
        "content": r.content, "curve": [{c: getattr(x, c) for c in cols} for x in points]}


@app.get("/experiments", tags=["counterfactual"])
def experiments(s: Db, _: Viewer) -> list[dict]:
    q = select(Experiment, ModelVersion).join(ModelVersion, ModelVersion.id == Experiment.model_version_id).order_by(
        ModelVersion.version.desc(), Experiment.name)
    return [{"engine_version": m.version, "engine_selected": m.selected, "name": x.name, "is_synthetic": x.is_synthetic,
             "description": x.description, "metrics": x.metrics} for x, m in s.execute(q)]
