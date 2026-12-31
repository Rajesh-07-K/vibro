from datetime import date, timedelta

import pytest
from pydantic import ValidationError
from vibro.config import ROOT, Settings
from vibro.schemas import ObservationIn
from vibro.security import farmer_pseudonym

BASE = dict(field_code="SYN-001", season="samba", season_year="2025-26", observation_date="2025-12-01",
            observer_code="SUR-001", observer_role="surveyor", latitude=10.6, longitude=79.95,
            condition="healthy", growth_stage="tillering")


def test_minimal_row():
    ObservationIn(**BASE)


@pytest.mark.parametrize("changes,msg", [
    ({"condition": "damaged"}, "visible_damage_percent is required"),
    ({"condition": "flood_exposed", "visible_damage_percent": 0}, "flood depth and duration"),
    ({"condition": "recovering"}, "recovery_percent is required"),
    ({"condition": "replanted"}, "replanting_date is required"),
    ({"visible_damage_percent": 60}, "healthy but"),
    ({"flood_depth_min_cm": 30}, "both minimum and maximum"),
    ({"flood_depth_min_cm": 30, "flood_depth_max_cm": 10}, "minimum exceeds maximum"),
    ({"observation_date": str(date.today() + timedelta(days=1))}, "in the future"),
    ({"planting_date": "2025-12-20"}, "planting_date is after"),
    ({"harvest_yield_kg_ha": 5000}, "requires growth_stage harvested"),
    ({"season_year": "2025-27"}, "consecutive years"),
    ({"latitude": None}, "latitude"),
    ({"officer_observations": "call 98765 43210"}, "identify a person"),
    ({"observer_code": "Some Name"}, "observer_code"),
])
def test_invalid_rows(changes, msg):
    with pytest.raises(ValidationError, match=msg):
        ObservationIn(**(BASE | changes))


def test_missing_required_values_are_all_reported():
    with pytest.raises(ValidationError) as e:
        ObservationIn()
    assert e.value.error_count() == 10


def test_pseudonym():
    a = farmer_pseudonym("Form 12-34", "s" * 32)
    assert a == farmer_pseudonym("form1234", "s" * 32) != farmer_pseudonym("form1234", "t" * 32)
    assert a.startswith("FRM-") and "1234" not in a
    with pytest.raises(ValueError):
        farmer_pseudonym("x", "short")


def test_evidence_directory_must_be_outside_repo():
    with pytest.raises(ValidationError, match="outside the repository"):
        Settings(database_url="x", evidence_dir=ROOT / "evidence")
