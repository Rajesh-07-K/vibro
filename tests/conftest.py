"""Fixtures. All records here are SYNTHETIC and are rolled back after each test."""
import json
import os
from datetime import date, timedelta

import pytest
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.orm import Session

os.environ["VIBRO_ALLOW_SYNTHETIC"] = "true"
from vibro.config import ROOT, Settings  # noqa: E402

_test_url = os.environ.get("VIBRO_TEST_DATABASE_URL")
if not _test_url and (ROOT / ".env").exists():
    secret = Settings(database_url="unused").test_database_url
    _test_url = secret.get_secret_value() if secret else None
# The application under test must never see the real database.
os.environ["VIBRO_DATABASE_URL"] = _test_url or "postgresql+psycopg://invalid@127.0.0.1:1/none_test"

from vibro.config import get_settings  # noqa: E402
from vibro.security import hash_key  # noqa: E402

KEYS = {"viewer": "test-viewer", "editor": "test-editor", "admin": "test-admin"}
FARMER = "FRM-0123456789AB"
# Origin of the synthetic region: open sea east of the delta coast, so it cannot be mistaken for real land.
X0, Y0 = 79.95, 10.60


def square(dx=0.0, dy=0.0, size=0.001):
    x, y = X0 + dx, Y0 + dy
    return {"type": "Polygon",
            "coordinates": [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]]}


def field_payload(code="SYN-001", geometry=None, **kw):
    base = dict(field_code=code, survey_number=code[-3:], village="Synthetic", district="Synthetic",
                pilot_region_code="SYN-REGION", farmer_id=FARMER, season="samba", season_year="2025-26",
                geometry=geometry or square(),
                data_source={"name": "synthetic fixtures", "source_type": "synthetic_test"})
    return base | kw


def consent_payload(**kw):
    base = dict(farmer_id=FARMER, form_version="1.0", language="ta", purposes=["research", "photo_evidence"],
                granted_on=str(date.today() - timedelta(days=30)), expires_on=str(date.today() + timedelta(days=365)),
                signed_form_ref="SYN-FORM-1", recorded_by="SYN-001")
    return base | kw


@pytest.fixture(autouse=True)
def settings(monkeypatch, tmp_path):
    monkeypatch.setenv("VIBRO_API_KEY_HASHES", json.dumps({r: hash_key(k) for r, k in KEYS.items()}))
    monkeypatch.setenv("VIBRO_EVIDENCE_DIR", str(tmp_path / "evidence"))
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture(scope="session")
def engine():
    if not _test_url:
        pytest.skip("VIBRO_TEST_DATABASE_URL is not configured")
    if not make_url(_test_url).database.endswith("_test"):
        # Opt-in for a newly created database only: it must hold no field records.
        probe = create_engine(_test_url)
        with probe.connect() as c:
            empty = c.scalar(text("select to_regclass('registry.fields') is not null")) and not c.scalar(
                text("select exists (select from registry.fields)"))
        probe.dispose()
        if os.environ.get("VIBRO_TEST_EMPTY_LIVE_DB") != "1" or not empty:
            pytest.exit("refusing to test against a database whose name does not end in _test", 2)
    from alembic import command
    from alembic.config import Config

    cfg = Config(ROOT / "alembic.ini")
    cfg.attributes["url"] = _test_url
    command.upgrade(cfg, "head")
    e = create_engine(_test_url)
    yield e
    e.dispose()


@pytest.fixture
def session(engine):
    with engine.connect() as c:
        outer = c.begin()
        with Session(c, join_transaction_mode="create_savepoint", expire_on_commit=False) as s:
            yield s
        outer.rollback()


@pytest.fixture
def region(session):
    from vibro import registry as reg

    r = reg.load_region(session, {"geometry": square(-0.005, -0.005, 0.03), "properties": {
        "code": "SYN-REGION", "name": "Synthetic", "district": "Synthetic", "source_name": "synthetic region",
        "source_type": "synthetic_test"}})
    reg.decide_region(session, r.code, "confirmed", "pytest")
    return r


@pytest.fixture
def client(session, region):
    from fastapi.testclient import TestClient
    from vibro.api.main import app
    from vibro.db import get_session

    def override():
        sp = session.begin_nested()
        try:
            yield session
            sp.commit()
        except BaseException:
            sp.rollback()
            raise

    app.dependency_overrides[get_session] = override
    with TestClient(app, headers={"X-API-Key": KEYS["editor"]}) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture
def consent(client):
    r = client.post("/consents", json=consent_payload())
    assert r.status_code == 201, r.text
    return r.json()
