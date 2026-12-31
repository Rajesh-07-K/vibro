"""Field registry service: every write path (API, file import) goes through register_field."""
from __future__ import annotations

import enum
import json
import uuid
from datetime import UTC, date, datetime

from geoalchemy2.shape import from_shape, to_shape
from pydantic import ValidationError
from shapely.geometry import mapping
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from . import geo
from .config import get_settings
from .models import (
    Consent,
    ConsentStatus,
    Correction,
    CropSeason,
    DataSource,
    Farmer,
    Field,
    PilotRegion,
    RegionStatus,
    VerificationStatus,
)
from .schemas import (
    ConsentIn,
    CorrectionIn,
    CropSeasonOut,
    DataSourceIn,
    FieldAttrs,
    FieldIn,
    FieldOut,
    FieldPatch,
    ImportReport,
    RegionOut,
    RowError,
)


class RegistryError(ValueError):
    status = 422


class Conflict(RegistryError):
    status = 409


class NotFound(RegistryError):
    status = 404


def explain(e: ValidationError) -> list[str]:
    return [f"{'.'.join(map(str, x['loc'])) or 'row'}: {x['msg'].removeprefix('Value error, ')}" for x in e.errors()]


def get_data_source(s: Session, src: DataSourceIn) -> DataSource:
    if src.is_synthetic and not get_settings().allow_synthetic:
        raise RegistryError("synthetic records are refused: this database holds genuine records only")
    row = s.scalar(select(DataSource).where(DataSource.name == src.name))
    if row is None:
        row = DataSource(**src.model_dump(), is_synthetic=src.is_synthetic)
        s.add(row)
        s.flush()
    elif row.source_type != src.source_type:
        raise Conflict(f"data source {src.name!r} already exists with type {row.source_type!r}")
    return row


# --- consent -----------------------------------------------------------------

def record_consent(s: Session, c: ConsentIn) -> Consent:
    if s.get(Farmer, c.farmer_id) is None:
        s.add(Farmer(farmer_id=c.farmer_id))
        s.flush()
    row = Consent(**c.model_dump())
    s.add(row)
    s.flush()
    return row


def withdraw_consent(s: Session, consent_id: uuid.UUID, when: date) -> Consent:
    c = s.get(Consent, consent_id)
    if c is None:
        raise NotFound("consent not found")
    if c.status is ConsentStatus.withdrawn:
        raise Conflict("consent is already withdrawn")
    if not c.granted_on <= when <= date.today():
        raise RegistryError("withdrawal date must be between the grant date and today")
    c.status, c.withdrawn_on = ConsentStatus.withdrawn, when
    s.flush()
    return c


def active_consent(s: Session, farmer_id: str, purpose: str = "research") -> Consent:
    c = s.scalar(
        select(Consent).where(
            Consent.farmer_id == farmer_id, Consent.status == ConsentStatus.granted,
            Consent.granted_on <= date.today(), Consent.expires_on > date.today(),
            Consent.purposes.any(purpose),
        ).order_by(Consent.expires_on.desc())
    )
    if c is None:
        raise RegistryError(f"farmer {farmer_id} has no active consent for {purpose}")
    return c


def _consented():
    """Fields whose own consent is still in force. Withdrawn or expired ones vanish from every read."""
    return Field.consent_id.in_(
        select(Consent.id).where(Consent.status == ConsentStatus.granted, Consent.expires_on > date.today())
    )


# --- fields ------------------------------------------------------------------

def register_field(s: Session, f: FieldIn) -> Field:
    region = s.scalar(select(PilotRegion).where(PilotRegion.code == f.pilot_region_code))
    if region is None:
        raise RegistryError(f"unknown pilot region {f.pilot_region_code}")
    if region.status is not RegionStatus.confirmed:
        raise RegistryError(f"pilot region {region.code} is {region.status.value}, not confirmed")
    consent = active_consent(s, f.farmer_id)
    source = get_data_source(s, f.data_source)
    # Serialise registrations so two overlapping fields cannot both pass the checks below.
    s.execute(text("select pg_advisory_xact_lock(hashtext('registry.fields'))"))
    if s.scalar(select(Field.id).where(Field.field_code == f.field_code)):
        raise Conflict(f"field_code {f.field_code} already exists")
    try:
        n = geo.normalise_field(f.geometry, f.crs, f.cultivated_area_ha)
    except geo.GeometryError as e:
        raise RegistryError(str(e)) from e

    flags = list(n.flags)
    _, inside = geo.overlap(n.geometry, to_shape(region.boundary))
    if inside == 0:
        raise RegistryError(f"field lies outside pilot region {region.code}")
    if inside < 1 - geo.OVERLAP_FRACTION:
        flags.append(f"crosses_region_boundary: {inside:.0%} inside {region.code}")

    boundary = from_shape(n.geometry, srid=4326)
    for other in s.scalars(select(Field).where(func.ST_Intersects(Field.boundary, boundary))):
        iou, frac = geo.overlap(n.geometry, to_shape(other.boundary))
        if iou >= geo.DUPLICATE_IOU:
            raise Conflict(f"duplicate of field {other.field_code} (overlap {iou:.0%})")
        if frac > geo.OVERLAP_FRACTION:
            flags.append(f"overlaps_field: {other.field_code} ({frac:.0%} of the smaller field)")
    twin = s.scalar(
        select(Field.field_code).where(
            func.lower(Field.village) == f.village.lower(), Field.survey_number == f.survey_number
        ).limit(1)
    )
    if twin:
        flags.append(f"survey_number_reused: also on {twin}")

    row = Field(
        field_code=f.field_code, pilot_region_id=region.id, farmer_id=f.farmer_id, consent_id=consent.id,
        survey_number=f.survey_number, village=f.village, district=f.district, boundary=boundary,
        centroid=from_shape(n.centroid, srid=4326), source_crs=n.source_crs, area_ha=round(n.area_ha, 4),
        cultivated_area_ha=f.cultivated_area_ha, irrigation=f.irrigation, quality_flags=flags,
        verification_status=VerificationStatus.needs_review if flags else VerificationStatus.unverified,
        data_source_id=source.id, is_synthetic=source.is_synthetic,
    )
    s.add(row)
    s.flush()
    s.add(CropSeason(field_id=row.id, season=f.season, season_year=f.season_year, variety=f.variety,
                     planting_date=f.planting_date))
    s.flush()
    return row


def import_fields(s: Session, gdf, source: DataSourceIn, dry_run: bool) -> ImportReport:
    """All-or-nothing import from a GeoDataFrame."""
    if gdf.crs is None:
        raise RegistryError("the file has no CRS; assign the correct one before importing")
    if gdf.empty:
        raise RegistryError("the file contains no features")
    crs = gdf.crs.to_string()
    errors, warnings, ok = [], [], 0
    outer = s.begin_nested()
    names = set(FieldAttrs.model_fields)
    for i, rec in enumerate(gdf.to_dict("records"), start=1):
        geom = rec.pop(gdf.geometry.name)
        attrs = {k: _clean(v) for k, v in rec.items() if k in names}
        attrs = {k: v for k, v in attrs.items() if v is not None}
        code = attrs.get("field_code")
        sp = s.begin_nested()
        try:
            if geom is None:
                raise RegistryError("geometry is missing")
            row = register_field(s, FieldIn(**attrs, geometry=mapping(geom), crs=crs, data_source=source))
            sp.commit()
            ok += 1
            if row.quality_flags:
                warnings.append(RowError(row=i, identifier=code, errors=row.quality_flags))
        except ValidationError as e:
            sp.rollback()
            errors.append(RowError(row=i, identifier=code, errors=explain(e)))
        except RegistryError as e:
            sp.rollback()
            errors.append(RowError(row=i, identifier=code, errors=[str(e)]))
    commit = not dry_run and not errors
    outer.commit() if commit else outer.rollback()
    return ImportReport(dry_run=dry_run, total=len(gdf), accepted=ok, committed=commit, errors=errors,
                        warnings=warnings)


def _clean(v):
    """Spreadsheet/GIS cell -> plain Python value, with blanks as None."""
    import pandas as pd

    if v is None or (not isinstance(v, (list, dict)) and pd.isna(v)):
        return None
    if isinstance(v, str):
        return v.strip() or None
    if isinstance(v, (pd.Timestamp, datetime)):
        return v.date()
    return v.item() if hasattr(v, "item") else v


def get_field(s: Session, code: str) -> Field:
    row = s.scalar(select(Field).where(Field.field_code == code, _consented()))
    if row is None:
        raise NotFound(f"field {code} not found")
    return row


def list_fields(s: Session, *, region=None, village=None, status=None, bbox=None, limit=50, offset=0):
    q = select(Field).where(_consented())
    if region:
        q = q.join(PilotRegion, PilotRegion.id == Field.pilot_region_id).where(PilotRegion.code == region)
    if village:
        q = q.where(func.lower(Field.village) == village.lower())
    if status:
        q = q.where(Field.verification_status == status)
    if bbox:
        q = q.where(func.ST_Intersects(Field.boundary, func.ST_MakeEnvelope(*bbox, 4326)))
    total = s.scalar(select(func.count()).select_from(q.subquery()))
    return total, list(s.scalars(q.order_by(Field.field_code).limit(limit).offset(offset)))


def field_out(s: Session, f: Field, full: bool) -> FieldOut:
    c = to_shape(f.centroid)
    nd = 6 if full else 2  # viewers see a location rounded to roughly 1 km
    seasons = s.scalars(select(CropSeason).where(CropSeason.field_id == f.id).order_by(CropSeason.season_year))
    out = FieldOut(
        id=f.id, field_code=f.field_code, pilot_region_code=s.get(PilotRegion, f.pilot_region_id).code,
        village=f.village, district=f.district, area_ha=f.area_ha, cultivated_area_ha=f.cultivated_area_ha,
        irrigation=f.irrigation, verification_status=f.verification_status,
        quality_flags=f.quality_flags if full else [], data_source=s.get(DataSource, f.data_source_id).name,
        is_synthetic=f.is_synthetic, source_crs=f.source_crs, centroid=(round(c.x, nd), round(c.y, nd)),
        seasons=[CropSeasonOut.model_validate(x) for x in seasons],
    )
    if full:
        out.survey_number, out.farmer_id, out.consent_id = f.survey_number, f.farmer_id, f.consent_id
        out.geometry = json.loads(s.scalar(select(func.ST_AsGeoJSON(f.boundary, 7))))
    return out


def correct_field(s: Session, code: str, c: CorrectionIn) -> Field:
    f = get_field(s, code)
    try:
        typed = FieldPatch(**c.changes).model_dump(include=set(c.changes))
    except ValidationError as e:
        raise RegistryError("; ".join(explain(e))) from e
    changed = False
    for k, new in typed.items():
        old = getattr(f, k)
        if new is None and k != "cultivated_area_ha":
            raise RegistryError(f"{k} cannot be cleared")
        if old == new:
            continue
        s.add(Correction(entity_type="field", entity_id=f.id, attribute=k, old_value=_json(old), new_value=_json(new),
                         reason=c.reason, corrected_by=c.corrected_by))
        setattr(f, k, new)
        changed = True
    if not changed:
        raise RegistryError("the correction changes nothing")
    s.flush()
    return f


def _json(v):
    return v.value if isinstance(v, enum.Enum) else v.isoformat() if isinstance(v, date) else v


# --- pilot regions -----------------------------------------------------------

def load_region(s: Session, feature: dict) -> PilotRegion:
    """Insert or refresh a region from pilot_regions.geojson. Never changes a recorded decision."""
    p = feature["properties"]
    mp, _ = geo.to_multipolygon(feature["geometry"], 4326)
    src = get_data_source(
        s, DataSourceIn(name=p["source_name"], source_type=p.get("source_type", "open_geodata"),
                        url=p.get("source_url"), licence=p.get("source_licence")))
    if p.get("retrieved_at"):
        src.retrieved_at = datetime.fromisoformat(p["retrieved_at"])
    row = s.scalar(select(PilotRegion).where(PilotRegion.code == p["code"]))
    if row is None:
        row = PilotRegion(code=p["code"], status=RegionStatus(p.get("status", "shortlisted")))
        if row.status is RegionStatus.confirmed:
            raise RegistryError("a file cannot confirm a region; record the decision explicitly")
        s.add(row)
    row.name, row.district, row.subdistrict = p["name"], p["district"], p.get("subdistrict")
    row.lgd_village_code, row.data_source_id = p.get("lgd_village_code"), src.id
    row.boundary, row.area_ha = from_shape(mp, srid=4326), round(geo.geodesic_area_ha(mp), 2)
    s.flush()
    return row


def decide_region(s: Session, code: str, status: str, by: str) -> PilotRegion:
    row = s.scalar(select(PilotRegion).where(PilotRegion.code == code))
    if row is None:
        raise NotFound(f"pilot region {code} not found")
    if row.status.value == status:
        raise Conflict(f"pilot region {code} is already {status}")
    s.add(Correction(entity_type="pilot_region", entity_id=row.id, attribute="status", old_value=row.status.value,
                     new_value=status, reason="pilot region decision", corrected_by=by))
    row.status = RegionStatus(status)
    confirmed = status == "confirmed"
    row.confirmed_by, row.confirmed_at = (by, datetime.now(UTC)) if confirmed else (None, None)
    s.flush()
    return row


def region_out(s: Session, r: PilotRegion) -> RegionOut:
    return RegionOut(
        code=r.code, name=r.name, subdistrict=r.subdistrict, district=r.district, status=r.status,
        lgd_village_code=r.lgd_village_code, confirmed_by=r.confirmed_by, area_ha=r.area_ha,
        geometry=json.loads(s.scalar(select(func.ST_AsGeoJSON(r.boundary, 7)))),
    )
