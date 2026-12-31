"""SQLAlchemy models. Schemas: registry, ground_truth, governance, pipeline, intelligence."""
from __future__ import annotations

import enum
import uuid
from datetime import date, datetime

from geoalchemy2 import Geometry
from sqlalchemy import (
    ARRAY,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

SCHEMAS = ("registry", "ground_truth", "governance", "pipeline", "intelligence")


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(table_name)s_%(column_0_N_name)s",
            "uq": "uq_%(table_name)s_%(column_0_N_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class RegionStatus(enum.StrEnum):
    shortlisted = "shortlisted"
    provisional = "provisional"  # chosen, pending verification; does not accept fields yet
    confirmed = "confirmed"
    rejected = "rejected"


class VerificationStatus(enum.StrEnum):
    unverified = "unverified"
    needs_review = "needs_review"
    verified = "verified"
    rejected = "rejected"


class Season(enum.StrEnum):
    kuruvai = "kuruvai"
    samba = "samba"
    thaladi = "thaladi"
    navarai = "navarai"


class Irrigation(enum.StrEnum):
    canal = "canal"
    borewell = "borewell"
    tank = "tank"
    rainfed = "rainfed"
    conjunctive = "conjunctive"
    unknown = "unknown"


class FieldCondition(enum.StrEnum):
    healthy = "healthy"
    stressed = "stressed"
    flood_exposed = "flood_exposed"
    damaged = "damaged"
    recovering = "recovering"
    replanted = "replanted"


class GrowthStage(enum.StrEnum):
    nursery = "nursery"
    transplanting = "transplanting"
    tillering = "tillering"
    panicle_initiation = "panicle_initiation"
    booting = "booting"
    heading = "heading"
    flowering = "flowering"
    grain_filling = "grain_filling"
    maturity = "maturity"
    harvested = "harvested"


class EventStatus(enum.StrEnum):
    provisional = "provisional"
    verified = "verified"


class EventType(enum.StrEnum):
    inundation = "inundation"
    cyclone = "cyclone"


class AreaKind(enum.StrEnum):
    test = "test"      # labelled test geometry; never a genuine field
    region = "region"
    field = "field"


class ExposureRole(enum.StrEnum):
    undetermined = "undetermined"
    treatment = "treatment"
    control = "control"


class ConsentStatus(enum.StrEnum):
    granted = "granted"
    withdrawn = "withdrawn"


def _enum(e: type[enum.Enum]) -> Enum:
    # Stored as VARCHAR + CHECK: easier to extend by migration than native PG enums.
    return Enum(e, native_enum=False, create_constraint=True, length=32, name=e.__name__.lower(),
                values_callable=lambda x: [m.value for m in x])


def _uuid_pk() -> Mapped[uuid.UUID]:
    return mapped_column(Uuid, primary_key=True, default=uuid.uuid4, server_default=text("gen_random_uuid()"))


class Timestamped:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class DataSource(Base, Timestamped):
    __tablename__ = "data_sources"
    __table_args__ = {"schema": "registry"}
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(200), unique=True)
    source_type: Mapped[str] = mapped_column(String(50))
    url: Mapped[str | None] = mapped_column(Text)
    licence: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    notes: Mapped[str | None] = mapped_column(Text)
    is_synthetic: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), default=False)


class PilotRegion(Base, Timestamped):
    __tablename__ = "pilot_regions"
    __table_args__ = (
        CheckConstraint("(status = 'confirmed') = (confirmed_at IS NOT NULL)", name="confirmation"),
        CheckConstraint("ST_IsValid(boundary)", name="valid_boundary"),
        Index("ix_pilot_regions_boundary", "boundary", postgresql_using="gist"),
        {"schema": "registry"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    subdistrict: Mapped[str | None] = mapped_column(String(120))
    district: Mapped[str] = mapped_column(String(120))
    lgd_village_code: Mapped[str | None] = mapped_column(String(20))
    status: Mapped[RegionStatus] = mapped_column(_enum(RegionStatus), default=RegionStatus.shortlisted)
    confirmed_by: Mapped[str | None] = mapped_column(String(120))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    boundary: Mapped[object] = mapped_column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=False))
    area_ha: Mapped[float] = mapped_column(Float)
    data_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.data_sources.id"))


class Farmer(Base):
    """Pseudonym only. Names, phone numbers and ID numbers are never stored here."""
    __tablename__ = "farmers"
    __table_args__ = {"schema": "governance"}
    farmer_id: Mapped[str] = mapped_column(String(24), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Consent(Base, Timestamped):
    __tablename__ = "consents"
    __table_args__ = (
        CheckConstraint("(status = 'withdrawn') = (withdrawn_on IS NOT NULL)", name="withdrawal"),
        CheckConstraint("expires_on > granted_on", name="period"),
        CheckConstraint("cardinality(purposes) > 0", name="purposes"),
        Index("ix_consents_farmer_id", "farmer_id"),
        {"schema": "governance"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    farmer_id: Mapped[str] = mapped_column(ForeignKey("governance.farmers.farmer_id"))
    status: Mapped[ConsentStatus] = mapped_column(_enum(ConsentStatus), default=ConsentStatus.granted)
    form_version: Mapped[str] = mapped_column(String(20))
    language: Mapped[str] = mapped_column(String(20))
    purposes: Mapped[list[str]] = mapped_column(ARRAY(String(50)))
    granted_on: Mapped[date] = mapped_column(Date)
    expires_on: Mapped[date] = mapped_column(Date)
    withdrawn_on: Mapped[date | None] = mapped_column(Date)
    signed_form_ref: Mapped[str] = mapped_column(String(200))
    recorded_by: Mapped[str] = mapped_column(String(120))


class Field(Base, Timestamped):
    __tablename__ = "fields"
    __table_args__ = (
        CheckConstraint("area_ha > 0", name="area_positive"),
        CheckConstraint("ST_IsValid(boundary)", name="valid_boundary"),
        Index("ix_fields_boundary", "boundary", postgresql_using="gist"),
        Index("ix_fields_centroid", "centroid", postgresql_using="gist"),
        Index("ix_fields_village_survey", "village", "survey_number"),
        {"schema": "registry"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    field_code: Mapped[str] = mapped_column(String(40), unique=True)
    pilot_region_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.pilot_regions.id"), index=True)
    farmer_id: Mapped[str] = mapped_column(ForeignKey("governance.farmers.farmer_id"), index=True)
    consent_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("governance.consents.id"), index=True)
    survey_number: Mapped[str] = mapped_column(String(40))
    village: Mapped[str] = mapped_column(String(120))
    district: Mapped[str] = mapped_column(String(120))
    boundary: Mapped[object] = mapped_column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=False))
    centroid: Mapped[object] = mapped_column(Geometry("POINT", srid=4326, spatial_index=False))
    source_crs: Mapped[str] = mapped_column(String(60))
    area_ha: Mapped[float] = mapped_column(Float)
    cultivated_area_ha: Mapped[float | None] = mapped_column(Float)
    irrigation: Mapped[Irrigation] = mapped_column(_enum(Irrigation), default=Irrigation.unknown)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        _enum(VerificationStatus), default=VerificationStatus.unverified
    )
    quality_flags: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    data_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.data_sources.id"))
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class CropSeason(Base, Timestamped):
    __tablename__ = "crop_seasons"
    __table_args__ = (
        UniqueConstraint("field_id", "season", "season_year"),
        CheckConstraint("season_year ~ '^[0-9]{4}-[0-9]{2}$'", name="season_year"),
        CheckConstraint("harvest_date IS NULL OR planting_date IS NULL OR harvest_date > planting_date", name="dates"),
        {"schema": "registry"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    field_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.fields.id"))
    season: Mapped[Season] = mapped_column(_enum(Season))
    season_year: Mapped[str] = mapped_column(String(7))
    crop: Mapped[str] = mapped_column(String(40), default="paddy")
    variety: Mapped[str | None] = mapped_column(String(80))
    planting_date: Mapped[date | None] = mapped_column(Date)
    harvest_date: Mapped[date | None] = mapped_column(Date)


class Observation(Base, Timestamped):
    __tablename__ = "observations"
    __table_args__ = (
        UniqueConstraint("field_id", "observed_on", "observer_code"),
        CheckConstraint("flood_depth_min_cm <= flood_depth_max_cm", name="depth_range"),
        CheckConstraint("flood_duration_min_days <= flood_duration_max_days", name="duration_range"),
        CheckConstraint("damage_percent BETWEEN 0 AND 100", name="damage_percent"),
        CheckConstraint("recovery_percent BETWEEN 0 AND 100", name="recovery_percent"),
        Index("ix_observations_location", "location", postgresql_using="gist"),
        Index("ix_observations_observed_on", "observed_on"),
        {"schema": "ground_truth"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    field_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.fields.id"))
    crop_season_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.crop_seasons.id"), index=True)
    observed_on: Mapped[date] = mapped_column(Date)
    observer_code: Mapped[str] = mapped_column(String(40))
    observer_role: Mapped[str] = mapped_column(String(40))
    location: Mapped[object] = mapped_column(Geometry("POINT", srid=4326, spatial_index=False))
    gps_accuracy_m: Mapped[float | None] = mapped_column(Float)
    condition: Mapped[FieldCondition] = mapped_column(_enum(FieldCondition))
    growth_stage: Mapped[GrowthStage] = mapped_column(_enum(GrowthStage))
    plant_height_cm: Mapped[float | None] = mapped_column(Float)
    flood_depth_min_cm: Mapped[float | None] = mapped_column(Float)
    flood_depth_max_cm: Mapped[float | None] = mapped_column(Float)
    flood_duration_min_days: Mapped[float | None] = mapped_column(Float)
    flood_duration_max_days: Mapped[float | None] = mapped_column(Float)
    damage_percent: Mapped[float | None] = mapped_column(Float)
    damage_description: Mapped[str | None] = mapped_column(Text)
    recovery_percent: Mapped[float | None] = mapped_column(Float)
    replanting_date: Mapped[date | None] = mapped_column(Date)
    officer_notes: Mapped[str | None] = mapped_column(Text)
    harvest_yield_kg_ha: Mapped[float | None] = mapped_column(Float)
    harvest_moisture_percent: Mapped[float | None] = mapped_column(Float)
    verification_status: Mapped[VerificationStatus] = mapped_column(
        _enum(VerificationStatus), default=VerificationStatus.unverified
    )
    quality_flags: Mapped[list] = mapped_column(JSONB, default=list, server_default=text("'[]'::jsonb"))
    data_source_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.data_sources.id"))
    is_synthetic: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class FloodEvent(Base, Timestamped):
    __tablename__ = "flood_events"
    __table_args__ = (CheckConstraint("period_end >= period_start", name="period"), {"schema": "ground_truth"})
    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(String(40), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    status: Mapped[EventStatus] = mapped_column(_enum(EventStatus), default=EventStatus.provisional)
    summary: Mapped[str] = mapped_column(Text)
    sources: Mapped[list] = mapped_column(JSONB)
    event_type: Mapped[EventType] = mapped_column(
        _enum(EventType), default=EventType.inundation, server_default=text("'inundation'"))
    # Regional context only. Says nothing about whether any one field was exposed.
    details: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))


class FieldExposure(Base, Timestamped):
    """Role of ONE field in ONE event. There is deliberately no village-level equivalent."""
    __tablename__ = "field_exposures"
    __table_args__ = (
        UniqueConstraint("field_id", "event_id"),
        CheckConstraint(
            "role = 'undetermined' OR (observation_id IS NOT NULL AND basis IS NOT NULL AND verified_by IS NOT NULL)",
            name="role_needs_evidence",
        ),
        {"schema": "ground_truth"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    field_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.fields.id"))
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ground_truth.flood_events.id"), index=True)
    role: Mapped[ExposureRole] = mapped_column(_enum(ExposureRole), default=ExposureRole.undetermined)
    observation_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ground_truth.observations.id"))
    basis: Mapped[str | None] = mapped_column(Text)
    verified_by: Mapped[str | None] = mapped_column(String(120))


class Evidence(Base):
    __tablename__ = "evidence"
    __table_args__ = (
        UniqueConstraint("observation_id", "sha256"),
        {"schema": "ground_truth"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    observation_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ground_truth.observations.id"))
    sha256: Mapped[str] = mapped_column(String(64))
    media_type: Mapped[str] = mapped_column(String(40))
    size_bytes: Mapped[int] = mapped_column(Integer)
    captured_at: Mapped[str | None] = mapped_column(String(40))
    gps: Mapped[object | None] = mapped_column(Geometry("POINT", srid=4326, spatial_index=False))
    distance_to_field_m: Mapped[float | None] = mapped_column(Float)
    uploaded_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Correction(Base):
    """Append-only: a database trigger rejects UPDATE and DELETE."""
    __tablename__ = "corrections"
    __table_args__ = (Index("ix_corrections_entity", "entity_type", "entity_id"), {"schema": "governance"})
    id: Mapped[uuid.UUID] = _uuid_pk()
    entity_type: Mapped[str] = mapped_column(String(40))
    entity_id: Mapped[uuid.UUID] = mapped_column(Uuid)
    attribute: Mapped[str] = mapped_column(String(60))
    old_value: Mapped[object | None] = mapped_column(JSONB)
    new_value: Mapped[object | None] = mapped_column(JSONB)
    reason: Mapped[str] = mapped_column(Text)
    corrected_by: Mapped[str] = mapped_column(String(120))
    corrected_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# --- Phase 2: satellite and weather observations -------------------------------------------------

class Area(Base, Timestamped):
    """A geometry the pipeline extracts data for. Test areas are kept apart from registry.fields."""
    __tablename__ = "areas"
    __table_args__ = (
        CheckConstraint("(kind = 'field') = (field_id IS NOT NULL)", name="field_link"),
        CheckConstraint("kind <> 'test' OR left(code, 5) = 'TEST-'", name="test_label"),
        CheckConstraint("ST_IsValid(boundary)", name="valid_boundary"),
        Index("ix_areas_boundary", "boundary", postgresql_using="gist"),
        {"schema": "pipeline"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    code: Mapped[str] = mapped_column(String(48), unique=True)
    kind: Mapped[AreaKind] = mapped_column(_enum(AreaKind))
    field_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("registry.fields.id"), unique=True)
    pilot_region_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("registry.pilot_regions.id"))
    boundary: Mapped[object] = mapped_column(Geometry("MULTIPOLYGON", srid=4326, spatial_index=False))
    area_ha: Mapped[float] = mapped_column(Float)
    terrain: Mapped[dict | None] = mapped_column(JSONB)
    notes: Mapped[str | None] = mapped_column(Text)


class ProcessingConfig(Base):
    __tablename__ = "processing_configs"
    __table_args__ = {"schema": "pipeline"}
    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    config: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PipelineRun(Base):
    __tablename__ = "runs"
    __table_args__ = ({"schema": "pipeline"},)
    id: Mapped[uuid.UUID] = _uuid_pk()
    area_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.areas.id"), index=True)
    config_id: Mapped[str] = mapped_column(ForeignKey("pipeline.processing_configs.id"))
    parameters: Mapped[dict] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(String(12), default="running")
    results: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SatelliteObservation(Base):
    __tablename__ = "satellite_observations"
    __table_args__ = (
        UniqueConstraint("area_id", "source", "scene_id", "config_id"),
        CheckConstraint("valid_pixels BETWEEN 0 AND expected_pixels", name="pixels"),
        CheckConstraint("ndvi BETWEEN -1 AND 1 AND ndwi BETWEEN -1 AND 1 AND ndmi BETWEEN -1 AND 1 "
                        "AND lswi BETWEEN -1 AND 1", name="index_range"),
        Index("ix_satellite_observations_area_time", "area_id", "acquired_at"),
        {"schema": "pipeline"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    area_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.areas.id"))
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.runs.id"), index=True)
    config_id: Mapped[str] = mapped_column(ForeignKey("pipeline.processing_configs.id"))
    source: Mapped[str] = mapped_column(String(24))
    scene_id: Mapped[str] = mapped_column(String(120))
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    platform: Mapped[str | None] = mapped_column(String(24))
    orbit_pass: Mapped[str | None] = mapped_column(String(12))
    relative_orbit: Mapped[int | None] = mapped_column(Integer)
    ndvi: Mapped[float | None] = mapped_column(Float)
    evi: Mapped[float | None] = mapped_column(Float)
    ndwi: Mapped[float | None] = mapped_column(Float)
    ndmi: Mapped[float | None] = mapped_column(Float)
    lswi: Mapped[float | None] = mapped_column(Float)
    vv_db: Mapped[float | None] = mapped_column(Float)
    vh_db: Mapped[float | None] = mapped_column(Float)
    incidence_angle_deg: Mapped[float | None] = mapped_column(Float)
    valid_pixels: Mapped[int] = mapped_column(Integer)
    expected_pixels: Mapped[int] = mapped_column(Integer)
    valid_fraction: Mapped[float] = mapped_column(Float)
    usable: Mapped[bool] = mapped_column(Boolean)
    quality_flags: Mapped[list] = mapped_column(JSONB)
    details: Mapped[dict] = mapped_column(JSONB)


class WeatherObservation(Base):
    __tablename__ = "weather_observations"
    __table_args__ = (UniqueConstraint("area_id", "source", "observed_on"), {"schema": "pipeline"})
    id: Mapped[uuid.UUID] = _uuid_pk()
    area_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.areas.id"))
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.runs.id"), index=True)
    source: Mapped[str] = mapped_column(String(24))
    observed_on: Mapped[date] = mapped_column(Date)
    rainfall_mm: Mapped[float | None] = mapped_column(Float)
    temp_mean_c: Mapped[float | None] = mapped_column(Float)
    temp_min_c: Mapped[float | None] = mapped_column(Float)
    temp_max_c: Mapped[float | None] = mapped_column(Float)
    solar_mj_m2: Mapped[float | None] = mapped_column(Float)
    wind_speed_10m_ms: Mapped[float | None] = mapped_column(Float)
    soil_water_m3m3: Mapped[float | None] = mapped_column(Float)
    soil_wetness_index: Mapped[float | None] = mapped_column(Float)
    quality_flags: Mapped[list] = mapped_column(JSONB)
    details: Mapped[dict] = mapped_column(JSONB)


class DatasetVersion(Base):
    __tablename__ = "dataset_versions"
    __table_args__ = (UniqueConstraint("name", "sha256"), {"schema": "pipeline"})
    id: Mapped[uuid.UUID] = _uuid_pk()
    area_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.areas.id"), index=True)
    config_id: Mapped[str] = mapped_column(ForeignKey("pipeline.processing_configs.id"))
    name: Mapped[str] = mapped_column(String(160))
    version: Mapped[int] = mapped_column(Integer)
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    row_count: Mapped[int | None] = mapped_column(Integer)
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ModelVersion(Base):
    """A trained model file with the evaluation it really got. `selected` marks the one used for predictions."""
    __tablename__ = "model_versions"
    __table_args__ = (
        UniqueConstraint("name", "version"),
        Index("uq_model_versions_selected", "name", unique=True, postgresql_where=text("selected")),
        {"schema": "intelligence"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    name: Mapped[str] = mapped_column(String(60))
    version: Mapped[int] = mapped_column(Integer)
    selected: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    path: Mapped[str] = mapped_column(Text)
    sha256: Mapped[str] = mapped_column(String(64))
    dataset_sha256: Mapped[str] = mapped_column(String(64))
    config_id: Mapped[str] = mapped_column(String(16))
    mlflow_run_id: Mapped[str | None] = mapped_column(String(40))
    metrics: Mapped[dict] = mapped_column(JSONB)
    details: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Fingerprint(Base):
    """State of one field-season using only observations up to `as_of`. Rows are never updated (trigger)."""
    __tablename__ = "fingerprints"
    __table_args__ = (
        UniqueConstraint("area_id", "season", "season_year", "as_of", "version"),
        CheckConstraint("season_year ~ '^[0-9]{4}-[0-9]{2}$'", name="season_year"),
        CheckConstraint("crop_class IN ('paddy', 'non_paddy', 'insufficient_evidence')", name="crop_class"),
        {"schema": "intelligence"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    area_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.areas.id"))
    season: Mapped[Season] = mapped_column(_enum(Season))
    season_year: Mapped[str] = mapped_column(String(7))
    as_of: Mapped[date] = mapped_column(Date)
    version: Mapped[int] = mapped_column(Integer)
    frozen_for_event_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("ground_truth.flood_events.id"),
                                                                   index=True)
    model_version_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("intelligence.model_versions.id"))
    crop_class: Mapped[str] = mapped_column(String(24))
    growth_stage: Mapped[str] = mapped_column(String(32))
    planting_from: Mapped[date | None] = mapped_column(Date)
    planting_to: Mapped[date | None] = mapped_column(Date)
    condition: Mapped[str] = mapped_column(String(32))
    content: Mapped[dict] = mapped_column(JSONB)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FloodExposure(Base):
    """Radar evidence of water in one area during one event. Never a statement about crop damage."""
    __tablename__ = "flood_exposures"
    __table_args__ = (
        UniqueConstraint("area_id", "event_id", "version"),
        CheckConstraint("duration_min_days <= duration_max_days", name="duration_range"),
        CheckConstraint("depth_min_cm <= depth_max_cm", name="depth_range"),
        {"schema": "intelligence"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    area_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.areas.id"))
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ground_truth.flood_events.id"), index=True)
    fingerprint_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("intelligence.fingerprints.id"))
    version: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(40))
    confidence: Mapped[str] = mapped_column(String(12))
    duration_min_days: Mapped[float | None] = mapped_column(Float)
    duration_max_days: Mapped[float | None] = mapped_column(Float)
    depth_min_cm: Mapped[float | None] = mapped_column(Float)
    depth_max_cm: Mapped[float | None] = mapped_column(Float)
    evidence: Mapped[dict] = mapped_column(JSONB)
    config_id: Mapped[str] = mapped_column(String(16))
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CounterfactualRun(Base):
    """One estimate of what an event did to the canopy indicator. Never damage, yield loss or compensation."""
    __tablename__ = "counterfactual_runs"
    __table_args__ = (
        UniqueConstraint("area_id", "event_id", "version"),
        CheckConstraint("verdict IN ('cannot_tell', 'no_deficit_beyond_uncertainty', 'experimental_deficit')",
                        name="verdict"),
        CheckConstraint("verdict <> 'cannot_tell' OR attributed IS NULL", name="no_number_without_answer"),
        CheckConstraint("attributed_lower <= attributed AND attributed <= attributed_upper", name="interval"),
        {"schema": "intelligence"},
    )
    id: Mapped[uuid.UUID] = _uuid_pk()
    area_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("pipeline.areas.id"))
    event_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("ground_truth.flood_events.id"), index=True)
    fingerprint_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intelligence.fingerprints.id"))
    flood_exposure_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intelligence.flood_exposures.id"))
    model_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intelligence.model_versions.id"))
    version: Mapped[int] = mapped_column(Integer)
    method: Mapped[str] = mapped_column(String(32))
    verdict: Mapped[str] = mapped_column(String(32))
    reasons: Mapped[list] = mapped_column(JSONB)
    pre_existing: Mapped[float | None] = mapped_column(Float)
    total_after_event: Mapped[float | None] = mapped_column(Float)
    attributed: Mapped[float | None] = mapped_column(Float)
    attributed_lower: Mapped[float | None] = mapped_column(Float)
    attributed_upper: Mapped[float | None] = mapped_column(Float)
    unexplained: Mapped[float | None] = mapped_column(Float)
    recovered_share: Mapped[float | None] = mapped_column(Float)
    content: Mapped[dict] = mapped_column(JSONB)
    sha256: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CounterfactualPoint(Base):
    """One 12-day period of a run. `period` 0 starts on the first day of the event."""
    __tablename__ = "counterfactual_points"
    __table_args__ = {"schema": "intelligence"}
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intelligence.counterfactual_runs.id", ondelete="CASCADE"),
                                              primary_key=True)
    period: Mapped[int] = mapped_column(Integer, primary_key=True)
    starts_on: Mapped[date] = mapped_column(Date)
    observed: Mapped[float | None] = mapped_column(Float)
    observed_error: Mapped[float | None] = mapped_column(Float)
    expected: Mapped[float | None] = mapped_column(Float)
    lower: Mapped[float | None] = mapped_column(Float)
    upper: Mapped[float | None] = mapped_column(Float)
    reference: Mapped[float | None] = mapped_column(Float)
    methods: Mapped[dict] = mapped_column(JSONB)


class Experiment(Base):
    """Measured performance of one engine version. `is_synthetic` marks results that rest on injected deficits."""
    __tablename__ = "experiments"
    __table_args__ = (UniqueConstraint("model_version_id", "name"), {"schema": "intelligence"})
    id: Mapped[uuid.UUID] = _uuid_pk()
    model_version_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("intelligence.model_versions.id"))
    name: Mapped[str] = mapped_column(String(60))
    is_synthetic: Mapped[bool] = mapped_column(Boolean)
    description: Mapped[str] = mapped_column(Text)
    metrics: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
