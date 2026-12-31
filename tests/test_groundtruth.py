import io

import openpyxl
import pandas as pd
import pytest
from conftest import KEYS, X0, Y0, field_payload
from PIL import Image
from vibro.config import ROOT, get_settings
from vibro.schemas import ObservationIn

pytestmark = pytest.mark.db
TEMPLATES = ROOT / "data/ground_truth/templates"
FORM = {"source_name": "synthetic fixtures", "source_type": "synthetic_test"}
ROW = dict(field_code="SYN-001", season="samba", season_year="2025-26", observation_date="2025-12-01",
           observer_code="SUR-001", observer_role="surveyor", latitude=Y0 + 0.0005, longitude=X0 + 0.0005,
           condition="flood_exposed", growth_stage="tillering", flood_depth_min_cm=20, flood_depth_max_cm=40,
           flood_duration_min_days=2, flood_duration_max_days=4, visible_damage_percent=35, photo_filenames="a.jpg")


@pytest.fixture
def field(client, consent):
    assert client.post("/fields", json=field_payload()).status_code == 201


def csv_bytes(*rows):
    return pd.DataFrame(rows, columns=list(ObservationIn.model_fields)).to_csv(index=False).encode()


def post(client, data, name="o.csv", dry_run="false"):
    return client.post("/imports/observations", data=FORM | {"dry_run": dry_run}, files={"file": (name, data)})


def test_all_conditions_import(client, field):
    extra = {"healthy": {"visible_damage_percent": None}, "stressed": {}, "flood_exposed": {}, "damaged": {},
             "recovering": {"recovery_percent": 40}, "replanted": {"replanting_date": "2025-11-20"}}
    rows = [ROW | {"condition": c, "observation_date": f"2025-12-0{i}"} | e
            for i, (c, e) in enumerate(extra.items(), start=1)]
    r = post(client, csv_bytes(*rows)).json()
    assert r["committed"] and r["accepted"] == 6 and not r["errors"], r
    assert len(client.get("/fields/SYN-001/observations").json()) == 6


def test_xlsx_template_roundtrip(client, field):
    wb = openpyxl.load_workbook(TEMPLATES / "ground_truth_template.xlsx")
    ws = wb["observations"]
    header = [c.value for c in ws[1]]
    assert header == list(ObservationIn.model_fields)
    for k, v in ROW.items():
        ws.cell(2, header.index(k) + 1, v)
    buf = io.BytesIO()
    wb.save(buf)
    r = post(client, buf.getvalue(), "o.xlsx").json()
    assert r["committed"] and r["total"] == 1, r


def test_blank_csv_template_is_rejected(client, field):
    r = post(client, (TEMPLATES / "ground_truth_template.csv").read_bytes())
    assert r.status_code == 422 and "no observation rows" in r.json()["detail"]


def test_errors_report_spreadsheet_rows_and_nothing_is_saved(client, field):
    rows = [ROW, ROW, ROW | {"observation_date": "2025-12-02", "growth_stage": None},
            ROW | {"field_code": "SYN-404"}, ROW | {"observation_date": "2025-12-03", "latitude": 11.5}]
    r = post(client, csv_bytes(*rows)).json()
    assert not r["committed"] and r["accepted"] == 1
    msgs = {e["row"]: e["errors"][0] for e in r["errors"]}
    assert "duplicate observation" in msgs[3] and "growth_stage" in msgs[4]
    assert "not registered" in msgs[5] and "km from the field" in msgs[6]
    assert client.get("/fields/SYN-001/observations").json() == []


def test_dry_run_and_review_flags(client, field):
    row = ROW | {"longitude": X0 - 0.002, "gps_accuracy_m": 35, "photo_filenames": None}
    r = post(client, csv_bytes(row), dry_run="true").json()
    assert not r["committed"] and r["accepted"] == 1
    text = " ".join(r["warnings"][0]["errors"])
    assert "gps_outside_field" in text and "poor_gps_accuracy" in text and "no_photo_listed" in text


def test_wrong_columns(client, field):
    r = post(client, b"field_code,farmer_name\nSYN-001,x\n")
    assert r.status_code == 422 and "farmer_name" in r.json()["detail"]


def test_exposure_is_per_field_and_needs_verified_evidence(client, field, session):
    from vibro import groundtruth as gt
    gt.load_event(session, {"code": "SYN-EVENT", "name": "Synthetic", "period_start": "2025-11-01",
                            "period_end": "2025-11-30", "status": "provisional", "summary": "x", "sources": []})
    admin = {"X-API-Key": KEYS["admin"]}
    url = "/fields/SYN-001/exposure"

    def put(**kw):
        return client.put(url, json={"event_code": "SYN-EVENT"} | kw, headers=admin)

    assert put(role="undetermined").json()["role"] == "undetermined"
    r = put(role="control")
    assert r.status_code == 422 and "observation_id" in r.text
    post(client, csv_bytes(ROW, ROW | {"observation_date": "2025-10-01"}))
    early, late = (o["id"] for o in client.get("/fields/SYN-001/observations").json())
    claim = dict(role="treatment", basis="water marks measured in this field", verified_by="OFF-001")
    assert "before the event" in put(observation_id=early, **claim).json()["detail"]
    assert "must be verified" in put(observation_id=late, **claim).json()["detail"]
    v = client.post(f"/observations/{late}/verification", headers=admin, json={
        "status": "verified", "verified_by": "OFF-001", "reason": "checked against the photographs"})
    assert v.status_code == 200, v.text
    assert put(observation_id=late, **claim).json()["role"] == "treatment"
    assert client.put(url, json={"event_code": "SYN-EVENT", "role": "undetermined"}).status_code == 403


def test_database_itself_rejects_unsupported_role(client, field, session):
    from sqlalchemy import text
    from sqlalchemy.exc import IntegrityError
    sql = """with e as (insert into ground_truth.flood_events(code, name, period_start, period_end, status, summary,
             sources) values ('SYN-X', 'x', '2025-11-01', '2025-11-02', 'provisional', 'x', '[]') returning id)
             insert into ground_truth.field_exposures(field_id, event_id, role)
             select f.id, e.id, 'control' from registry.fields f, e"""
    with pytest.raises(IntegrityError, match="role_needs_evidence"), session.begin_nested():
        session.execute(text(sql))


def photo(lat, lon):
    im, buf = Image.new("RGB", (8, 8), "green"), io.BytesIO()
    exif = Image.Exif()

    def dms(v):
        return (float(int(v)), float(int(v % 1 * 60)), v * 60 % 1 * 60)
    exif.get_ifd(0x8825).update({1: "N", 2: dms(lat), 3: "E", 4: dms(lon)})
    im.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def test_evidence(client, field):
    post(client, csv_bytes(ROW))
    oid = client.get("/fields/SYN-001/observations").json()[0]["id"]

    def up(data):
        return client.post(f"/observations/{oid}/evidence", data={"uploaded_by": "SUR-001"},
                           files={"file": ("../../evil.jpg", data, "image/jpeg")})

    data = photo(ROW["latitude"], ROW["longitude"])
    r = up(data)
    assert r.status_code == 201, r.text
    assert r.json()["distance_to_field_m"] == 0 and r.json()["warnings"] == []
    stored = [p for p in get_settings().evidence_dir.rglob("*") if p.is_file()]
    assert [p.stem for p in stored] == [r.json()["sha256"]]
    url = f"/evidence/{r.json()['id']}"
    assert client.get(url).content == data
    assert client.get(url, headers={"X-API-Key": KEYS["viewer"]}).status_code == 403
    assert "already attached" in up(data).json()["detail"]
    assert "only JPEG" in up(b"MZ not an image").json()["detail"]
    assert "from the field" in up(photo(10.7, 79.7)).json()["warnings"][0]
    stored[0].write_bytes(b"tampered")
    assert "integrity" in client.get(url).json()["detail"]
