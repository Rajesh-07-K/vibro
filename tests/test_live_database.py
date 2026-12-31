"""Read-only checks of the real database. Run explicitly: pytest -m live"""
import pytest
from sqlalchemy import create_engine, text
from vibro.config import ROOT, Settings
from vibro.db import database_status

pytestmark = pytest.mark.live


@pytest.fixture(scope="module")
def conn():
    if not (ROOT / ".env").exists():
        pytest.skip(".env is missing")
    import os
    saved = os.environ.pop("VIBRO_DATABASE_URL", None)  # conftest points this at the test database
    url = Settings().database_url.get_secret_value()
    if saved:
        os.environ["VIBRO_DATABASE_URL"] = saved
    e = create_engine(url)
    with e.connect() as c:
        c.execute(text("set transaction read only"))
        yield c
    e.dispose()


def test_identity_and_migration(conn):
    st = database_status(conn.engine)
    assert st["database"] == "vibro_ai" and st["postgis"].startswith("3.")
    assert conn.scalar(text("select version_num from alembic_version")) == "0005"


def test_role_is_restricted(conn):
    assert conn.execute(text("select current_user, rolsuper, rolcreatedb, rolcreaterole from pg_roles "
                             "where rolname = current_user")).one() == ("vibro_app", False, False, False)


def test_regions_and_event_loaded_but_not_confirmed(conn):
    rows = dict(conn.execute(text("select lgd_village_code, status from registry.pilot_regions")).all())
    assert set(rows) == {"637695", "637746", "637779"}
    events = dict(conn.execute(text("select code, status from ground_truth.flood_events")).all())
    assert events == dict.fromkeys(["NGP-2025-10", "NGP-2025-11", "CYC-2018-GAJA", "CYC-2020-NIVAR",
                                    "CYC-2020-BUREVI", "CYC-2025-DITWAH"], "provisional")
    assert conn.scalar(text("select count(*) from ground_truth.field_exposures where role <> 'undetermined'")) == 0


def test_pipeline_areas_are_not_genuine_fields(conn):
    assert conn.scalar(text("select count(*) from registry.fields")) == 0
    assert set(conn.scalars(text("select distinct kind from pipeline.areas"))) <= {"test", "region"}


def test_stored_observations_are_plausible_and_traceable(conn):
    assert conn.scalar(text("select count(*) from pipeline.satellite_observations")) > 0
    bad = {
        "usable without a value": "satellite_observations where usable and ndvi is null and vv_db is null",
        "backscatter out of range": "satellite_observations where vv_db not between -40 and 15",
        "vh above vv": "satellite_observations where usable and vh_db > vv_db",
        "no dataset": "satellite_observations where details->>'dataset' is null",
        "temperature": "weather_observations where temp_mean_c not between 15 and 40",
        "temperature order": "weather_observations where temp_min_c > temp_mean_c or temp_mean_c > temp_max_c",
        "rainfall": "weather_observations where rainfall_mm not between 0 and 600",
        "soil water": "weather_observations where soil_water_m3m3 not between 0 and 1",
    }
    got = {k: conn.scalar(text(f"select count(*) from pipeline.{v}")) for k, v in bad.items()}
    assert not any(got.values()), got


def test_intelligence_results_are_consistent_and_modest(conn):
    assert conn.scalar(text("select count(*) from intelligence.model_versions "
                            "where selected and name = 'paddy_classifier'")) == 1
    bad = {
        "fingerprint sees its event": "fingerprints f join ground_truth.flood_events e on e.id = f.frozen_for_event_id "
                                      "where f.as_of >= e.period_start",
        "observation after as_of": "fingerprints f, jsonb_array_elements((f.content->'curve'->'optical')::jsonb "
                                   "|| (f.content->'curve'->'radar')::jsonb) x where (x->>'date')::date > f.as_of",
        "duration order": "flood_exposures where duration_max_days < duration_min_days",
        "depth order": "flood_exposures where depth_max_cm < depth_min_cm",
        "high confidence without calibration": "flood_exposures where confidence = 'high'",
    }
    got = {k: conn.scalar(text(f"select count(*) from intelligence.{v}")) for k, v in bad.items()}
    assert not any(got.values()), got


def test_counterfactual_results_are_consistent_and_modest(conn):
    assert conn.scalar(text("select count(*) from intelligence.model_versions "
                            "where selected and name = 'counterfactual_engine'")) == 1
    runs = "counterfactual_runs r join intelligence.model_versions m on m.id = r.model_version_id where "
    bad = {
        "answer although the placebo test failed": runs + "r.verdict <> 'cannot_tell' "
                                                          "and not (m.metrics->>'placebo_passed')::boolean",
        "cannot tell without a reason": "counterfactual_runs where verdict = 'cannot_tell' and reasons = '[]'",
        "interval order": "counterfactual_points where lower > upper",
        "injected deficits not marked synthetic": "experiments where name like 'hidden%' and not is_synthetic",
        "simulation used": "counterfactual_runs where content->'simulation'->>'status' <> 'blocked'",
    }
    got = {k: conn.scalar(text(f"select count(*) from intelligence.{v}")) for k, v in bad.items()}
    assert not any(got.values()), got


def test_no_synthetic_records(conn):
    for t in ("registry.fields", "ground_truth.observations", "registry.data_sources"):
        assert conn.scalar(text(f"select count(*) from {t} where is_synthetic")) == 0
