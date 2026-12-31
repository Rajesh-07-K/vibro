from __future__ import annotations

import re
import uuid
from datetime import date
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, field_validator, model_validator
from pydantic import Field as F

from .models import (
    ConsentStatus,
    ExposureRole,
    FieldCondition,
    GrowthStage,
    Irrigation,
    RegionStatus,
    Season,
    VerificationStatus,
)

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
FarmerId = Annotated[str, StringConstraints(pattern=r"^FRM-[0-9A-F]{12}$")]
Code = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z0-9][A-Z0-9\-]{2,39}$")]
SeasonYear = Annotated[str, StringConstraints(pattern=r"^\d{4}-\d{2}$")]
PURPOSES = {"research", "satellite_validation", "photo_evidence", "insurance_record_linkage"}


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", from_attributes=True)


def check_season_year(v: str) -> str:
    if int(v[5:]) != (int(v[:4]) + 1) % 100:
        raise ValueError("season_year must span consecutive years, e.g. 2025-26")
    return v


class DataSourceIn(Model):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
    source_type: Literal["field_survey", "government_record", "insurance_record", "open_geodata", "synthetic_test"]
    url: str | None = None
    licence: str | None = None
    notes: str | None = None

    @property
    def is_synthetic(self) -> bool:
        return self.source_type == "synthetic_test"


class ConsentIn(Model):
    farmer_id: FarmerId
    form_version: Text
    language: Literal["ta", "en"]
    purposes: list[str]
    granted_on: date
    expires_on: date
    signed_form_ref: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]
    recorded_by: Text

    @field_validator("purposes")
    @classmethod
    def _purposes(cls, v):
        if not v or set(v) - PURPOSES:
            raise ValueError(f"purposes must be a non-empty subset of {sorted(PURPOSES)}")
        return sorted(set(v))

    @model_validator(mode="after")
    def _dates(self):
        if self.granted_on > date.today():
            raise ValueError("granted_on is in the future")
        if self.expires_on <= self.granted_on:
            raise ValueError("expires_on must be after granted_on")
        return self


class ConsentOut(Model):
    id: uuid.UUID
    farmer_id: str
    status: ConsentStatus
    purposes: list[str]
    granted_on: date
    expires_on: date
    withdrawn_on: date | None


class CropSeasonIn(Model):
    season: Season
    season_year: SeasonYear
    crop: Literal["paddy"] = "paddy"
    variety: Text | None = None
    planting_date: date | None = None
    harvest_date: date | None = None

    _sy = field_validator("season_year")(check_season_year)


class CropSeasonOut(CropSeasonIn):
    model_config = ConfigDict(extra="ignore", from_attributes=True)
    id: uuid.UUID


class FieldAttrs(Model):
    """Field attributes without geometry: also the property schema for file imports."""
    field_code: Code
    survey_number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
    village: Text
    district: Text
    pilot_region_code: Code
    farmer_id: FarmerId
    cultivated_area_ha: Annotated[float, F(gt=0, le=50)] | None = None
    irrigation: Irrigation = Irrigation.unknown
    season: Season
    season_year: SeasonYear
    variety: Text | None = None
    planting_date: date | None = None

    _sy = field_validator("season_year")(check_season_year)


class FieldIn(FieldAttrs):
    geometry: dict[str, Any]
    crs: str = "EPSG:4326"
    data_source: DataSourceIn


class FieldOut(Model):
    id: uuid.UUID
    field_code: str
    pilot_region_code: str
    village: str
    district: str
    area_ha: float
    cultivated_area_ha: float | None
    irrigation: Irrigation
    verification_status: VerificationStatus
    quality_flags: list[str]
    data_source: str
    is_synthetic: bool
    source_crs: str
    centroid: tuple[float, float]
    seasons: list[CropSeasonOut]
    # None for viewers
    survey_number: str | None = None
    farmer_id: str | None = None
    consent_id: uuid.UUID | None = None
    geometry: dict[str, Any] | None = None


class FieldPage(Model):
    total: int
    items: list[FieldOut]


CORRECTABLE = {
    "survey_number", "village", "district", "cultivated_area_ha", "irrigation", "verification_status",
}


class CorrectionIn(Model):
    changes: dict[str, Any]
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=1000)]
    corrected_by: Text

    @field_validator("changes")
    @classmethod
    def _keys(cls, v):
        if not v or set(v) - CORRECTABLE:
            raise ValueError(f"changes must be a non-empty subset of {sorted(CORRECTABLE)}")
        return v


class FieldPatch(Model):
    """Types for corrected values."""
    survey_number: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)] | None = None
    village: Text | None = None
    district: Text | None = None
    cultivated_area_ha: Annotated[float, F(gt=0, le=50)] | None = None
    irrigation: Irrigation | None = None
    verification_status: VerificationStatus | None = None


class RegionOut(Model):
    code: str
    name: str
    subdistrict: str | None
    district: str
    lgd_village_code: str | None
    status: RegionStatus
    confirmed_by: str | None
    area_ha: float
    geometry: dict[str, Any]


class RegionDecision(Model):
    status: Literal["confirmed", "provisional", "rejected", "shortlisted"]
    decided_by: Text


Num = Annotated[float, F(ge=0)]
Pct = Annotated[float, F(ge=0, le=100)]


class ObservationIn(Model):
    """One ground-truth template row."""
    field_code: Code
    season: Season
    season_year: SeasonYear
    observation_date: date
    observer_code: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Z]{2,5}-\d{2,5}$")]
    observer_role: Literal["surveyor", "agri_officer", "agronomist", "farmer_reported"]
    latitude: Annotated[float, F(ge=-90, le=90)]
    longitude: Annotated[float, F(ge=-180, le=180)]
    gps_accuracy_m: Num | None = None
    condition: FieldCondition
    crop_variety: Text | None = None
    planting_date: date | None = None
    growth_stage: GrowthStage
    plant_height_cm: Annotated[float, F(gt=0, le=250)] | None = None
    flood_depth_min_cm: Annotated[float, F(ge=0, le=500)] | None = None
    flood_depth_max_cm: Annotated[float, F(ge=0, le=500)] | None = None
    flood_duration_min_days: Annotated[float, F(ge=0, le=60)] | None = None
    flood_duration_max_days: Annotated[float, F(ge=0, le=60)] | None = None
    visible_damage_percent: Pct | None = None
    visible_damage_description: Annotated[str, StringConstraints(max_length=2000)] | None = None
    recovery_percent: Pct | None = None
    replanting_date: date | None = None
    photo_filenames: Annotated[str, StringConstraints(max_length=1000)] | None = None
    officer_observations: Annotated[str, StringConstraints(max_length=2000)] | None = None
    harvest_yield_kg_ha: Annotated[float, F(ge=0, le=15000)] | None = None
    harvest_moisture_percent: Annotated[float, F(ge=0, le=60)] | None = None

    _sy = field_validator("season_year")(check_season_year)

    @field_validator("visible_damage_description", "officer_observations")
    @classmethod
    def _no_personal_numbers(cls, v):
        # Aadhaar (12 digits) or Indian mobile numbers must never enter free text.
        if v and re.search(r"(?<!\d)(?:\d[ -]?){9,11}\d(?!\d)", v):
            raise ValueError("free text contains a long number that may identify a person; remove it")
        return v

    @model_validator(mode="after")
    def _consistency(self):
        errs = []
        if self.observation_date > date.today():
            errs.append("observation_date is in the future")
        if self.planting_date and self.planting_date > self.observation_date:
            errs.append("planting_date is after observation_date")
        for name in ("flood_depth", "flood_duration"):
            unit = "cm" if name == "flood_depth" else "days"
            lo, hi = getattr(self, f"{name}_min_{unit}"), getattr(self, f"{name}_max_{unit}")
            if (lo is None) != (hi is None):
                errs.append(f"{name} needs both minimum and maximum")
            elif lo is not None and lo > hi:
                errs.append(f"{name} minimum exceeds maximum")
        C = FieldCondition
        if self.condition in (C.flood_exposed, C.damaged) and self.visible_damage_percent is None:
            errs.append(f"visible_damage_percent is required when condition is {self.condition.value}")
        if self.condition is C.flood_exposed and (
            self.flood_depth_max_cm is None or self.flood_duration_max_days is None
        ):
            errs.append("flood depth and duration ranges are required when condition is flood_exposed")
        if self.condition is C.recovering and self.recovery_percent is None:
            errs.append("recovery_percent is required when condition is recovering")
        if self.condition is C.replanted and self.replanting_date is None:
            errs.append("replanting_date is required when condition is replanted")
        if self.replanting_date and self.replanting_date > self.observation_date:
            errs.append("replanting_date is after observation_date")
        if self.condition is C.healthy and (self.visible_damage_percent or 0) > 10:
            errs.append("condition is healthy but visible_damage_percent exceeds 10")
        if self.harvest_yield_kg_ha is not None and self.growth_stage is not GrowthStage.harvested:
            errs.append("harvest_yield_kg_ha requires growth_stage harvested")
        if errs:
            raise ValueError("; ".join(errs))
        return self


class VerificationIn(Model):
    status: Literal["verified", "needs_review", "rejected"]
    verified_by: Text
    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=1000)]


class ExposureIn(Model):
    event_code: Code
    role: ExposureRole
    observation_id: uuid.UUID | None = None
    basis: Annotated[str, StringConstraints(strip_whitespace=True, min_length=10, max_length=2000)] | None = None
    verified_by: Text | None = None

    @model_validator(mode="after")
    def _evidence(self):
        if self.role is not ExposureRole.undetermined and not (
            self.observation_id and self.basis and self.verified_by
        ):
            raise ValueError("treatment and control need observation_id, basis and verified_by for this field")
        return self


class ExposureOut(Model):
    field_code: str
    event_code: str
    role: ExposureRole
    observation_id: uuid.UUID | None
    basis: str | None
    verified_by: str | None


class RowError(Model):
    row: int
    identifier: str | None
    errors: list[str]


class ImportReport(Model):
    dry_run: bool
    total: int
    accepted: int
    committed: bool
    errors: list[RowError]
    warnings: list[RowError]


class EvidenceOut(Model):
    id: uuid.UUID
    sha256: str
    media_type: str
    size_bytes: int
    distance_to_field_m: float | None
    warnings: list[str]
