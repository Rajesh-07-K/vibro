"""Pipeline rules. Observations here are SYNTHETIC and rolled back; genuine data is checked in the last test."""
import json
from datetime import UTC, date, datetime

import numpy as np
import pytest
from conftest import consent_payload, field_payload, square
from shapely.geometry import box
from sqlalchemy import func, select
from vibro.geo import _project
from vibro.models import Area, SatelliteObservation, WeatherObservation
from vibro.pipeline import config, dataset, indices, runner, satellite, weather
from vibro.registry import NotFound, RegistryError

D0, D1 = date(2025, 10, 1), date(2025, 10, 10)


def utm_square(size, x=360000, y=1172000):
    return _project(box(x, y, x + size, y + size), 32644, 4326)


def test_index_formulas():
    b = dict(B2=0.04, B3=0.08, B4=0.05, B8=0.45, B8A=0.46, B11=0.20)
    got = {n: indices.compute(n, **b) for n in indices.EXPRESSIONS}
    assert got == pytest.approx({
        "ndvi": 0.8, "evi": 2.5 * 0.40 / (0.45 + 0.30 - 0.30 + 1), "ndwi": -0.37 / 0.53, "ndmi": 0.26 / 0.66,
        "lswi": 0.25 / 0.65})
    assert indices.linear_to_db(0.1) == pytest.approx(-10) and indices.linear_to_db(0) is None


def test_season_windows_cross_the_year():
    assert config.season_window("samba", "2025-26") == (date(2025, 8, 1), date(2026, 2, 28))
    assert config.season_window("samba", "2023-24")[1] == date(2024, 2, 29)
    for bad in ("2025-27", "2025"):
        with pytest.raises(ValueError):
            config.season_window("samba", bad)


def test_boundary_pixels_are_dropped_or_flagged():
    zone, flags = satellite._zone(utm_square(150), 7.1, 10, 10)
    x0, _, x1, _ = _project(zone, 4326, 32644).bounds
    assert flags == [] and x1 - x0 == pytest.approx(150 - 14.2, abs=0.1)
    small = utm_square(30)
    assert satellite._zone(small, 7.1, 10, 10) == (small, ["mixed_boundary_pixels"])


def test_valid_pixel_thresholds():
    assert satellite.quality(100, 100, 10) == (1.0, [])
    assert satellite.quality(50, 100, 10)[1] == ["low_valid_fraction"]
    assert satellite.quality(5, 5, 10)[1] == ["too_few_pixels"]
    assert satellite.quality(0, 100, 10) == (0.0, ["no_valid_pixels"])


def test_imd_import(tmp_path):
    m = {"station": "SYN", "date_column": "Date", "date_format": "%d-%m-%Y", "columns": {"rainfall_mm": "Rain"}}
    f = tmp_path / "r.csv"
    f.write_text("Date,Rain\n01-10-2025,12.5\n02-10-2025,-99.9\n")
    a, b = weather.imd_csv(f, m)
    assert a["rainfall_mm"] == 12.5 and a["quality_flags"] == []
    assert b["rainfall_mm"] is None and b["quality_flags"] == ["missing:rainfall_mm"]
    f.write_text("Date,Rain\n01-10-2025,1\n01-10-2025,2\n")
    with pytest.raises(ValueError, match="row 3: duplicate"):
        weather.imd_csv(f, m)


def sat_row(scene, day, valid=100, **kw):
    return {"source": "sentinel2_sr", "scene_id": scene, "acquired_at": datetime(2025, 10, day, 5, tzinfo=UTC),
            "platform": "SYN", "relative_orbit": 1, "ndvi": 0.5, "valid_pixels": valid, "expected_pixels": 100,
            "valid_fraction": valid / 100, "usable": valid >= 60, "quality_flags": [], "details": {}} | kw


@pytest.fixture
def area(session, region):
    return runner.add_test_area(session, "TEST-SYN-01", "SYN-REGION", square(), "synthetic")


@pytest.fixture
def stub(monkeypatch):
    """Replace the network with recorded calls."""
    calls = {"scenes": [sat_row("A", 3), sat_row("B", 8, valid=20)], "skip": [], "days": []}

    def s2(geom, start, end, skip):
        calls["skip"].append(set(skip))
        return [r for r in calls["scenes"] if r["scene_id"] not in skip]

    def era5(geom, start, end):
        calls["days"].append((start, end))
        return [weather._finish({"source": "era5_land", "observed_on": date(2025, 10, d), "rainfall_mm": 1.0,
                                 "details": {}}, ("rainfall_mm",) if d != 5 else ("rainfall_mm", "temp_mean_c"))
                for d in range(start.day, min(end.day, 8) + 1)]

    monkeypatch.setitem(runner.SATELLITE, "sentinel2_sr", s2)
    monkeypatch.setitem(runner.WEATHER, "era5_land", era5)
    monkeypatch.setattr(satellite, "terrain", lambda g: {"elevation_mean_m": 2.0, "pixels": 9})
    return calls


def count(s, m):
    return s.scalar(select(func.count()).select_from(m))


def test_runs_are_incremental_and_never_duplicate(session, area, stub):
    src = ("sentinel2_sr", "era5_land")
    r1 = runner.run_area(session, area, D0, D1, src)
    assert r1.status == "completed" and r1.results["era5_land"] == {"retrieved": 8, "stored": 8, "missing_days": 3}
    stub["scenes"].append(sat_row("C", 9))
    r2 = runner.run_area(session, area, D0, D1, src)
    assert stub["skip"][1] == {"A", "B"} and r2.results["sentinel2_sr"]["stored"] == 1
    # Only the incomplete day and the two absent days are asked for again.
    assert stub["days"][1] == (date(2025, 10, 5), D1) and r2.results["era5_land"]["stored"] == 1
    assert count(session, SatelliteObservation) == 3 and count(session, WeatherObservation) == 8
    assert runner.store_satellite(session, r2, [sat_row("A", 3)]) == 0


def test_a_failing_source_is_recorded_and_keeps_the_rest(session, area, stub, monkeypatch):
    def broken(*a):
        raise RuntimeError("service down")

    monkeypatch.setitem(runner.WEATHER, "nasa_power", broken)
    r = runner.run_area(session, area, D0, D1, ("nasa_power", "sentinel2_sr"))
    assert r.status == "partial" and "service down" in r.results["nasa_power"]["error"]
    assert count(session, SatelliteObservation) == 2


def test_series_is_chronological_versioned_and_not_gap_filled(session, area, stub, tmp_path):
    stub["scenes"].append(sat_row("A2", 3, valid=70))  # neighbouring tile of the same overpass
    runner.run_area(session, area, D0, D1, ("sentinel2_sr", "era5_land"))
    df = dataset.season_series(session, area, D0, D1)
    assert len(df) == 10 and df.date.is_monotonic_increasing and set(df.area_kind) == {"test"}
    assert df.scene_id.dropna().tolist() == ["A", "B"] and df.ndvi.notna().sum() == 2
    out = dataset.summarise(df, D0, D1)
    assert out["weather"]["era5_land"]["missing_rainfall_days"] == 2 and out["satellite"]["sentinel2_sr"]["usable"] == 1
    v1 = dataset.export_season(session, area, D0, D1, "t", tmp_path)
    assert dataset.export_season(session, area, D0, D1, "t", tmp_path).id == v1.id
    stub["scenes"].append(sat_row("C", 9))
    runner.run_area(session, area, D0, D1, ("sentinel2_sr",))
    assert dataset.export_season(session, area, D0, D1, "t", tmp_path).version == 2


def test_test_areas_stay_apart_from_genuine_fields(session, region, area):
    from vibro.models import Field

    assert count(session, Field) == 0
    with pytest.raises(RegistryError, match="start with TEST-"):
        runner.add_test_area(session, "F-1", "SYN-REGION", square(), "x")
    with pytest.raises(RegistryError, match="not inside"):
        runner.add_test_area(session, "TEST-X", "SYN-REGION", square(0, 0.1), "x")


def test_withdrawn_consent_blocks_the_pipeline(session, client):
    c = client.post("/consents", json=consent_payload()).json()
    assert client.post("/fields", json=field_payload()).status_code == 201
    assert runner.resolve_area(session, field="SYN-001").field_id is not None
    from vibro.registry import withdraw_consent

    withdraw_consent(session, c["id"], date.today())
    for q in ({"field": "SYN-001"}, {"area": "SYN-001"}):
        with pytest.raises(NotFound):
            runner.resolve_area(session, **q)
    assert count(session, Area) == 1


@pytest.mark.earthengine
def test_genuine_indices_match_an_independent_calculation():
    """Recompute a clear scene from raw pixels, without the pipeline's Earth Engine expressions."""
    import ee

    satellite.init()
    f = json.loads((config.ROOT / "data/metadata/test_areas.geojson").read_text(encoding="utf-8"))["features"][2]
    from shapely.geometry import shape

    geom, day = shape(f["geometry"]), date(2025, 10, 31)
    rows = [r for r in satellite.sentinel2(geom, day, day, set()) if r["valid_fraction"] == 1]
    assert rows, "expected the clear scene of 31 October 2025"
    r = rows[0]
    x0, y0, _, _ = (round(v) for v in _project(geom, 4326, 32644).bounds)
    img = ee.Image(f"COPERNICUS/S2_SR_HARMONIZED/{r['scene_id']}").select(["B2", "B3", "B4", "B8"])
    n = 13  # 150 m square minus the boundary pixel on each side
    px = ee.data.computePixels({"expression": img, "fileFormat": "NUMPY_NDARRAY", "grid": {
        "dimensions": {"width": n, "height": n}, "crsCode": r["details"]["crs"], "affineTransform": {
            "scaleX": 10, "shearX": 0, "translateX": x0 + 10, "shearY": 0, "scaleY": -10, "translateY": y0 + 140}}})
    b = {k: px[k] / 10_000 for k in px.dtype.names}
    assert r["expected_pixels"] == n * n
    assert r["ndvi"] == pytest.approx(np.mean((b["B8"] - b["B4"]) / (b["B8"] + b["B4"])), abs=1e-5)
    assert r["ndwi"] == pytest.approx(np.mean((b["B3"] - b["B8"]) / (b["B3"] + b["B8"])), abs=1e-5)
    assert r["evi"] == pytest.approx(
        np.mean(2.5 * (b["B8"] - b["B4"]) / (b["B8"] + 6 * b["B4"] - 7.5 * b["B2"] + 1)), abs=1e-5)
