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
    assert conn.scalar(text("select version_num from alembic_version")) == "0002"


def test_role_is_restricted(conn):
    assert conn.execute(text("select current_user, rolsuper, rolcreatedb, rolcreaterole from pg_roles "
                             "where rolname = current_user")).one() == ("vibro_app", False, False, False)


def test_regions_and_event_loaded_but_not_confirmed(conn):
    rows = dict(conn.execute(text("select lgd_village_code, status from registry.pilot_regions")).all())
    assert set(rows) == {"637695", "637746", "637779"}
    assert conn.scalar(text("select count(*) from ground_truth.flood_events where code = 'NGP-2025-10'")) == 1


def test_no_synthetic_records(conn):
    for t in ("registry.fields", "ground_truth.observations", "registry.data_sources"):
        assert conn.scalar(text(f"select count(*) from {t} where is_synthetic")) == 0
