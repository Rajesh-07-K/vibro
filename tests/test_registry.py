import geopandas as gpd
import pytest
from conftest import FARMER, KEYS, consent_payload, field_payload, square
from geoalchemy2 import Geography
from shapely.geometry import shape
from sqlalchemy import cast, func, select, text
from sqlalchemy.exc import DBAPIError
from vibro.models import Correction, Field

pytestmark = pytest.mark.db


def add(client, *a, **kw):
    return client.post("/fields", json=field_payload(*a, **kw))


def test_postgis_and_spatial_indexes(session):
    assert session.scalar(text("select postgis_version()"))
    gist = set(session.scalars(text("select indexname from pg_indexes where indexdef like '%USING gist%'")))
    assert {"ix_fields_boundary", "ix_fields_centroid", "ix_pilot_regions_boundary", "ix_observations_location"} <= gist


def test_register_and_area_agrees_with_postgis(client, consent, session):
    r = add(client)
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["verification_status"] == "unverified" and body["quality_flags"] == [] and body["is_synthetic"]
    pg = session.scalar(select(func.ST_Area(cast(Field.boundary, Geography))))
    assert body["area_ha"] == pytest.approx(pg / 1e4, abs=1e-4)


def test_consent_is_required_and_withdrawal_hides_field(client, session):
    assert "no active consent" in add(client).json()["detail"]
    c = client.post("/consents", json=consent_payload()).json()
    assert add(client).status_code == 201
    assert client.post(f"/consents/{c['id']}/withdraw").json()["status"] == "withdrawn"
    assert client.get("/fields/SYN-001").status_code == 404
    assert client.get("/fields").json()["total"] == 0
    assert add(client, "SYN-002", square(0.002)).status_code == 422
    due = client.get("/retention-due", headers={"X-API-Key": KEYS["admin"]}).json()
    assert [d["field_code"] for d in due] == ["SYN-001"]


@pytest.mark.parametrize("bad", [
    {"purposes": []}, {"purposes": ["marketing"]}, {"expires_on": "2020-01-01"}, {"granted_on": "2999-01-01"},
    {"farmer_id": "A real name"},
])
def test_consent_validation(client, bad):
    assert client.post("/consents", json=consent_payload(**bad)).status_code == 422


def test_consent_without_research_purpose_is_not_enough(client):
    client.post("/consents", json=consent_payload(purposes=["photo_evidence"]))
    assert "no active consent" in add(client).json()["detail"]


def test_duplicates_and_overlaps(client, consent):
    assert add(client).status_code == 201
    assert "already exists" in add(client).json()["detail"]
    r = add(client, "SYN-002", square(0.00001))
    assert r.status_code == 409 and "duplicate of field SYN-001" in r.json()["detail"]
    r = add(client, "SYN-003", square(0.0005))
    assert r.status_code == 201 and r.json()["verification_status"] == "needs_review"
    assert any("overlaps_field: SYN-001" in f for f in r.json()["quality_flags"])
    r = add(client, "SYN-004", square(0.0015))
    assert r.json()["quality_flags"] == []  # shares only an edge with SYN-003
    r = add(client, "SYN-005", square(0.005), survey_number="001")
    assert any("survey_number_reused" in f for f in r.json()["quality_flags"])


def test_region_boundary_checks(client, consent):
    r = add(client, geometry=square(-0.02))
    assert r.status_code == 422 and "outside pilot region" in r.json()["detail"]
    r = add(client, geometry=square(-0.0055))
    assert any("crosses_region_boundary" in f for f in r.json()["quality_flags"])


@pytest.mark.parametrize("status", ["rejected", "provisional"])
def test_unconfirmed_region_refuses_fields(client, consent, status):
    r = client.post("/pilot-regions/SYN-REGION/decision", json={"status": status, "decided_by": "pytest"},
                    headers={"X-API-Key": KEYS["admin"]})
    assert r.status_code == 200
    assert "not confirmed" in add(client).json()["detail"]


def test_synthetic_refused_by_default(client, consent, monkeypatch):
    from vibro.config import get_settings
    monkeypatch.setenv("VIBRO_ALLOW_SYNTHETIC", "false")
    get_settings.cache_clear()
    assert "synthetic records are refused" in add(client).json()["detail"]


def test_roles(client, consent):
    add(client)
    assert client.get("/fields", headers={"X-API-Key": "wrong"}).status_code == 401
    v = {"X-API-Key": KEYS["viewer"]}
    body = client.get("/fields/SYN-001", headers=v).json()
    assert body["farmer_id"] is body["survey_number"] is body["geometry"] is body["consent_id"] is None
    assert FARMER not in str(body)
    assert client.post("/fields", json=field_payload("SYN-009"), headers=v).status_code == 403
    assert client.get("/fields?bbox=79,10,80,11", headers=v).status_code == 403
    assert client.get("/retention-due").status_code == 403


def test_bbox_filter(client, consent):
    add(client)
    assert client.get("/fields?bbox=79.94,10.59,79.96,10.61").json()["total"] == 1
    assert client.get("/fields?bbox=79.0,10.0,79.1,10.1").json()["total"] == 0
    assert client.get("/fields?bbox=1,2,3").status_code == 422


def test_correction_history_is_kept_and_immutable(client, consent, session):
    add(client)
    r = client.post("/fields/SYN-001/corrections", json={
        "changes": {"irrigation": "canal", "survey_number": "12/3"}, "reason": "checked against the land record",
        "corrected_by": "SUR-001"})
    assert r.status_code == 200 and r.json()["irrigation"] == "canal"
    rows = session.scalars(select(Correction).where(Correction.entity_type == "field")).all()
    assert {(c.attribute, c.old_value, c.new_value) for c in rows} == {
        ("irrigation", "unknown", "canal"), ("survey_number", "001", "12/3")}
    for sql in ("update governance.corrections set reason='x'", "delete from governance.corrections"):
        with pytest.raises(DBAPIError, match="append-only"), session.begin_nested():
            session.execute(text(sql))
    bad = {"changes": {"area_ha": 9}, "reason": "should not be allowed", "corrected_by": "SUR-001"}
    assert client.post("/fields/SYN-001/corrections", json=bad).status_code == 422


@pytest.mark.parametrize("driver,name", [("GeoJSON", "f.geojson"), ("GPKG", "f.gpkg")])
def test_file_import(client, consent, tmp_path, driver, name):
    def rec(code, geom):
        p = field_payload(code)
        return {k: v for k, v in p.items() if k not in ("geometry", "data_source")} | {"geometry": shape(geom)}

    gdf = gpd.GeoDataFrame([rec("SYN-001", square()), rec("SYN-002", square(0.002))], crs=4326)
    if driver == "GPKG":
        gdf = gdf.to_crs(32644)
    gdf.to_file(tmp_path / name, driver=driver)
    form = {"source_name": "synthetic fixtures", "source_type": "synthetic_test"}

    def post(**kw):
        return client.post("/imports/fields", data=form | kw, files={"file": (name, (tmp_path / name).read_bytes())})

    r = post().json()
    assert (r["dry_run"], r["accepted"], r["committed"]) == (True, 2, False)
    assert client.get("/fields").json()["total"] == 0
    assert post(dry_run="false").json()["committed"]
    assert client.get("/fields").json()["total"] == 2
    again = post(dry_run="false").json()
    assert not again["committed"] and len(again["errors"]) == 2


def test_import_is_all_or_nothing_and_needs_crs(client, consent, session):
    from vibro import registry as reg
    from vibro.schemas import DataSourceIn
    src = DataSourceIn(name="synthetic fixtures", source_type="synthetic_test")
    good = {k: v for k, v in field_payload().items() if k not in ("geometry", "data_source")}
    rows = [good | {"geometry": shape(square())},
            good | {"field_code": "SYN-002", "village": None, "geometry": shape(square(0.002))}]
    gdf = gpd.GeoDataFrame(rows, crs=4326)
    rep = reg.import_fields(session, gdf, src, dry_run=False)
    assert not rep.committed and rep.errors[0].row == 2 and "village" in rep.errors[0].errors[0]
    assert session.scalar(select(func.count()).select_from(Field)) == 0
    with pytest.raises(reg.RegistryError, match="no CRS"):
        reg.import_fields(session, gpd.GeoDataFrame(rows), src, dry_run=False)


def test_unreadable_file(client):
    r = client.post("/imports/fields", data={"source_name": "synthetic fixtures", "source_type": "synthetic_test"},
                    files={"file": ("x.geojson", b"not json")})
    assert r.status_code == 422


def test_health(client):
    assert client.get("/health/db").json()["status"] == "ok"
