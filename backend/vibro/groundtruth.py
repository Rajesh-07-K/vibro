"""Ground-truth import, evidence storage and retention reporting."""
from __future__ import annotations

import hashlib
import io
import os
from datetime import date
from pathlib import Path

import pandas as pd
from geoalchemy2.shape import from_shape, to_shape
from pydantic import ValidationError
from shapely.geometry import Point
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import geo
from .config import get_settings
from .models import (
    Consent,
    ConsentStatus,
    Correction,
    CropSeason,
    EventStatus,
    EventType,
    Evidence,
    ExposureRole,
    Field,
    FieldCondition,
    FieldExposure,
    FloodEvent,
    Observation,
    VerificationStatus,
)
from .registry import NotFound, RegistryError, _clean, active_consent, explain, get_data_source, get_field
from .schemas import DataSourceIn, ExposureIn, ImportReport, ObservationIn, RowError

SHEET = "observations"
MAX_GPS_OFFSET_M = 50.0    # beyond this the observation is flagged for review
MAX_EVIDENCE_BYTES = 15 * 2**20
MAGIC = {b"\xff\xd8\xff": ("image/jpeg", ".jpg"), b"\x89PNG\r\n\x1a\n": ("image/png", ".png"),
         b"%PDF-": ("application/pdf", ".pdf")}


def read_table(path_or_buffer, filename: str) -> pd.DataFrame:
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        df = pd.read_csv(path_or_buffer, dtype=object, encoding="utf-8-sig")
    elif suffix == ".xlsx":
        df = pd.read_excel(path_or_buffer, sheet_name=SHEET, dtype=object)
    else:
        raise RegistryError("use the .xlsx or .csv template")
    df.columns = [str(c).strip() for c in df.columns]
    expected = set(ObservationIn.model_fields)
    unknown, missing = set(df.columns) - expected, expected - set(df.columns)
    if unknown or missing:
        raise RegistryError(
            f"column mismatch; missing: {sorted(missing) or 'none'}, unknown: {sorted(unknown) or 'none'}")
    df = df.dropna(how="all")
    if df.empty:
        raise RegistryError("the file contains no observation rows")
    return df


def import_observations(s: Session, df: pd.DataFrame, source: DataSourceIn, dry_run: bool) -> ImportReport:
    """All-or-nothing. Row numbers match the spreadsheet (header is row 1)."""
    errors, warnings, ok = [], [], 0
    outer = s.begin_nested()
    src = get_data_source(s, source)
    for idx, rec in zip(df.index, df.to_dict("records"), strict=True):
        n = int(idx) + 2
        vals = {k: v for k, v in ((k, _clean(v)) for k, v in rec.items()) if v is not None}
        code = vals.get("field_code")
        sp = s.begin_nested()
        try:
            flags = _add_observation(s, ObservationIn(**vals), src)
            sp.commit()
            ok += 1
            if flags:
                warnings.append(RowError(row=n, identifier=code, errors=flags))
        except (ValidationError, RegistryError) as e:
            sp.rollback()
            msgs = explain(e) if isinstance(e, ValidationError) else [str(e)]
            errors.append(RowError(row=n, identifier=None if code is None else str(code), errors=msgs))
    commit = not dry_run and not errors
    outer.commit() if commit else outer.rollback()
    return ImportReport(dry_run=dry_run, total=len(df), accepted=ok, committed=commit, errors=errors,
                        warnings=warnings)


def _add_observation(s: Session, o: ObservationIn, src) -> list[str]:
    try:
        f = get_field(s, o.field_code)
    except NotFound as e:
        raise RegistryError(f"field {o.field_code} is not registered or its consent is no longer active") from e
    active_consent(s, f.farmer_id)
    if f.is_synthetic != src.is_synthetic:
        raise RegistryError("synthetic and genuine records cannot be mixed on one field")
    season = s.scalar(select(CropSeason).where(CropSeason.field_id == f.id, CropSeason.season == o.season,
                                               CropSeason.season_year == o.season_year))
    if season is None:
        season = CropSeason(field_id=f.id, season=o.season, season_year=o.season_year)
        s.add(season)
        s.flush()
    flags = []
    for attr, new in (("variety", o.crop_variety), ("planting_date", o.planting_date)):
        old = getattr(season, attr)
        if old is None:
            setattr(season, attr, new)
        elif new is not None and new != old:
            flags.append(f"{attr}_conflict: registry has {old}, row has {new}")
    dup = select(Observation.id).where(Observation.field_id == f.id, Observation.observed_on == o.observation_date,
                                       Observation.observer_code == o.observer_code)
    if s.scalar(dup):
        raise RegistryError("duplicate observation: same field, date and observer")
    pt = Point(o.longitude, o.latitude)
    d = geo.distance_m(pt, to_shape(f.boundary))
    if d > 5_000:
        raise RegistryError(f"GPS point is {d / 1000:.1f} km from the field; check latitude and longitude")
    if d > MAX_GPS_OFFSET_M:
        flags.append(f"gps_outside_field: {d:.0f} m away")
    if o.gps_accuracy_m and o.gps_accuracy_m > 20:
        flags.append(f"poor_gps_accuracy: {o.gps_accuracy_m:.0f} m")
    if o.condition is not FieldCondition.healthy and not o.photo_filenames:
        flags.append("no_photo_listed")
    s.add(Observation(
        field_id=f.id, crop_season_id=season.id, observed_on=o.observation_date, observer_code=o.observer_code,
        observer_role=o.observer_role, location=from_shape(pt, srid=4326), gps_accuracy_m=o.gps_accuracy_m,
        condition=o.condition, growth_stage=o.growth_stage, plant_height_cm=o.plant_height_cm,
        flood_depth_min_cm=o.flood_depth_min_cm, flood_depth_max_cm=o.flood_depth_max_cm,
        flood_duration_min_days=o.flood_duration_min_days, flood_duration_max_days=o.flood_duration_max_days,
        damage_percent=o.visible_damage_percent, damage_description=o.visible_damage_description,
        recovery_percent=o.recovery_percent, replanting_date=o.replanting_date, officer_notes=o.officer_observations,
        harvest_yield_kg_ha=o.harvest_yield_kg_ha, harvest_moisture_percent=o.harvest_moisture_percent,
        quality_flags=flags, data_source_id=src.id, is_synthetic=src.is_synthetic,
        verification_status=VerificationStatus.needs_review if flags else VerificationStatus.unverified,
    ))
    s.flush()
    return flags


# --- flood events and per-field exposure --------------------------------------

def load_event(s: Session, e: dict) -> FloodEvent:
    """Insert or refresh an event from configs/flood_events.json."""
    row = s.scalar(select(FloodEvent).where(FloodEvent.code == e["code"]))
    if row is None:
        row = FloodEvent(code=e["code"])
        s.add(row)
    row.name, row.summary, row.sources = e["name"], e["summary"], e["sources"]
    row.status = EventStatus(e["status"])
    row.event_type, row.details = EventType(e.get("event_type", "inundation")), e.get("details", {})
    row.period_start, row.period_end = date.fromisoformat(e["period_start"]), date.fromisoformat(e["period_end"])
    s.flush()
    return row


def set_exposure(s: Session, field_code: str, x: ExposureIn) -> FieldExposure:
    f = get_field(s, field_code)
    event = s.scalar(select(FloodEvent).where(FloodEvent.code == x.event_code))
    if event is None:
        raise NotFound(f"flood event {x.event_code} not found")
    if x.observation_id:
        o = s.get(Observation, x.observation_id)
        if o is None or o.field_id != f.id:
            raise RegistryError("the observation does not belong to this field")
        if o.observed_on < event.period_start:
            raise RegistryError("the observation was made before the event")
        if x.role is not ExposureRole.undetermined and o.verification_status is not VerificationStatus.verified:
            raise RegistryError("the observation must be verified before it can support a treatment or control role")
    row = s.scalar(select(FieldExposure).where(FieldExposure.field_id == f.id, FieldExposure.event_id == event.id))
    if row is None:
        row = FieldExposure(field_id=f.id, event_id=event.id, role=ExposureRole.undetermined)
        s.add(row)
        s.flush()
    if row.role is not x.role:
        s.add(Correction(entity_type="field_exposure", entity_id=row.id, attribute="role", old_value=row.role.value,
                         new_value=x.role.value, reason=x.basis or "set to undetermined",
                         corrected_by=x.verified_by or "unspecified"))
    row.role, row.observation_id, row.basis, row.verified_by = x.role, x.observation_id, x.basis, x.verified_by
    s.flush()
    return row


def verify_observation(s: Session, observation_id, status: str, by: str, reason: str) -> Observation:
    o, _ = get_observation(s, observation_id)
    if o.verification_status.value == status:
        raise RegistryError(f"observation is already {status}")
    s.add(Correction(entity_type="observation", entity_id=o.id, attribute="verification_status",
                     old_value=o.verification_status.value, new_value=status, reason=reason, corrected_by=by))
    o.verification_status = VerificationStatus(status)
    s.flush()
    return o


# --- evidence ----------------------------------------------------------------

def _exif(data: bytes) -> tuple[Point | None, str | None]:
    from PIL import Image, UnidentifiedImageError

    try:
        with Image.open(io.BytesIO(data)) as im:
            exif = im.getexif()
            gps, taken = exif.get_ifd(0x8825), exif.get_ifd(0x8769).get(0x9003) or exif.get(0x0132)
    except (UnidentifiedImageError, OSError, ValueError) as e:
        raise RegistryError("the image cannot be read") from e
    try:
        lat, lon = (sum(float(x) / 60**i for i, x in enumerate(gps[k])) for k in (2, 4))
        pt = Point(-lon if gps.get(3) == "W" else lon, -lat if gps.get(1) == "S" else lat)
    except (KeyError, TypeError, ValueError, ZeroDivisionError):
        pt = None
    return pt, str(taken)[:40] if taken else None


def evidence_path(sha: str, media_type: str) -> Path:
    root = get_settings().evidence_dir
    if root is None:
        raise RegistryError("VIBRO_EVIDENCE_DIR is not configured")
    ext = next(e for m, e in MAGIC.values() if m == media_type)
    return root / sha[:2] / f"{sha}{ext}"


def get_observation(s: Session, observation_id) -> tuple[Observation, Field]:
    o = s.get(Observation, observation_id)
    f = s.get(Field, o.field_id) if o else None
    if f is None:
        raise NotFound("observation not found")
    try:
        get_field(s, f.field_code)  # applies the consent filter
    except NotFound as e:
        raise NotFound("observation not found") from e
    return o, f


def store_evidence(s: Session, observation_id, data: bytes, uploaded_by: str) -> tuple[Evidence, list[str]]:
    o, f = get_observation(s, observation_id)
    active_consent(s, f.farmer_id, "photo_evidence")
    if len(data) > MAX_EVIDENCE_BYTES:
        raise RegistryError("file exceeds 15 MB")
    # Trust content, not the client-supplied name or type.
    kind = next((v[0] for k, v in MAGIC.items() if data.startswith(k)), None)
    if kind is None:
        raise RegistryError("only JPEG, PNG and PDF files are accepted")
    sha, warnings, pt, taken, dist = hashlib.sha256(data).hexdigest(), [], None, None, None
    if s.scalar(select(Evidence.id).where(Evidence.observation_id == o.id, Evidence.sha256 == sha)):
        raise RegistryError("this file is already attached to the observation")
    if kind.startswith("image/"):
        pt, taken = _exif(data)
        if pt is None:
            warnings.append("photo has no GPS metadata")
        else:
            dist = geo.distance_m(pt, to_shape(f.boundary))
            if dist > MAX_GPS_OFFSET_M:
                warnings.append(f"photo was taken {dist:.0f} m from the field")
    path = evidence_path(sha, kind)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        os.replace(tmp, path)
    row = Evidence(observation_id=o.id, sha256=sha, media_type=kind, size_bytes=len(data), captured_at=taken,
                   gps=from_shape(pt, srid=4326) if pt else None, distance_to_field_m=dist, uploaded_by=uploaded_by)
    s.add(row)
    s.flush()
    return row, warnings


def load_evidence(s: Session, evidence_id) -> tuple[Evidence, bytes]:
    row = s.get(Evidence, evidence_id)
    if row is None:
        raise NotFound("evidence not found")
    get_observation(s, row.observation_id)
    try:
        data = evidence_path(row.sha256, row.media_type).read_bytes()
    except FileNotFoundError as e:
        raise NotFound("evidence file is missing from storage") from e
    if hashlib.sha256(data).hexdigest() != row.sha256:
        raise RegistryError("evidence file failed its integrity check")
    return row, data


# --- retention ---------------------------------------------------------------

def retention_due(s: Session) -> list[dict]:
    """Fields whose consent was withdrawn or has expired, for a human to act on. Deletes nothing."""
    q = select(Field.field_code, Field.farmer_id, Consent.status, Consent.withdrawn_on, Consent.expires_on).join(
        Consent, Consent.id == Field.consent_id
    ).where((Consent.status == ConsentStatus.withdrawn) | (Consent.expires_on <= date.today()))
    return [dict(r._mapping) for r in s.execute(q.order_by(Field.field_code))]
