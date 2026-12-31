"""Phase 3 rules. Series here are invented to exercise the code; they are never training data or results."""
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from conftest import square
from sqlalchemy import text
from vibro.intelligence import crop, features, flood, service, stages, stress
from vibro.models import FloodEvent, SatelliteObservation
from vibro.pipeline import runner

START = date(2020, 9, 1)


def series(transplant=30, days=165, start=START, optical=True, orbit=19, noise=0.0):
    """Flooded field, canopy growth, ripening."""
    rng, rows = np.random.default_rng(1), []
    for t in range(0, days + 1, 12):
        age = t - transplant
        vh = -17 if age < -10 else -23 if age < 12 else min(-15, -23 + (age - 12) * 0.2)
        rows.append({"date": start + timedelta(days=t), "source": "sentinel1_grd", "orbit_pass": "DESCENDING",
                     "relative_orbit": orbit, "vh_db": vh + rng.normal(0, noise), "vv_db": vh + 7})
    for t in range(0, days + 1, 10) if optical else []:
        age = t - transplant
        evi = 0.2 if age < -10 else 0.1 if age < 10 else 0.1 + 0.5 * np.exp(-(((age - 65) / 28) ** 2))
        rows.append({"date": start + timedelta(days=t), "source": "sentinel2_sr", "ndvi": min(0.9, evi * 1.4),
                     "evi": evi, "lswi": 0.25 if -10 <= age < 60 else 0.05, "ndwi": -0.3})
    cols = ["date", "source", "orbit_pass", "relative_orbit", "ndvi", "evi", "lswi", "ndwi", "vv_db", "vh_db"]
    return pd.DataFrame(rows, columns=cols).assign(usable=True, valid_fraction=1.0)


def test_nothing_after_as_of_reaches_the_features():
    df, as_of = series(), START + timedelta(days=90)
    rain = pd.DataFrame({"date": [START + timedelta(days=i) for i in range(166)], "rainfall_mm": 1.0})
    a = features.compute(df, rain, START, as_of)
    spoiled, wet = df.copy(), rain.copy()
    late = pd.to_datetime(spoiled.date).dt.date > as_of
    spoiled.loc[late, ["ndvi", "evi", "lswi", "ndwi", "vv_db", "vh_db"]] = 99.0
    wet.loc[wet.date > as_of, "rainfall_mm"] = 999.0
    assert late.any()
    pd.testing.assert_series_equal(pd.Series(a), pd.Series(features.compute(spoiled, wet, START, as_of)))


def test_missing_optical_data_stays_missing():
    f = features.compute(series(optical=False), None, START, START + timedelta(days=120))
    assert np.isnan(f["ndvi_max"]) and np.isnan(f["rain_total"]) and f["n_s2"] == 0 and f["optical_gap_days"] == 120
    assert features.evidence(f) == []  # radar alone suffices
    assert features.evidence(f | {"n_s1": 2.0})  # neither sensor does


def test_radar_orbits_are_never_mixed():
    df = pd.concat([series(), series(orbit=165).iloc[:4]])
    assert set(features.radar(df).relative_orbit) == {19}


@pytest.mark.parametrize(("p", "reasons", "out"), [
    (0.9, [], "paddy"), (0.1, [], "non_paddy"), (0.6, [], "insufficient_evidence"),
    (0.99, ["few_scenes"], "insufficient_evidence")])
def test_decision(p, reasons, out):
    assert crop.decide(p, {"paddy": 0.8, "non_paddy": 0.2}, reasons) == out


def test_evaluation_folds_share_no_field_or_block():
    rows = [{"uid": f"{s}/{b}/{i}", "set": s, "country": s[:3], "block": f"{s[:3]}_{b}", "label": "paddy",
             "crop": "x", "cutoff": 165} for s in ("AAA-1", "AAA-2", "BBB-1") for b in range(6) for i in range(3)]
    df, seen = pd.DataFrame(rows), set()
    for proto, _, a, b in crop.splits(df):
        seen.add(proto)
        assert len(a) and len(b) and not set(df.iloc[a].block) & set(df.iloc[b].block)
        if proto == "unseen_season_and_block":
            assert not set(df.iloc[a].set) & set(df.iloc[b].set)
    assert seen == {"unseen_block", "unseen_country", "unseen_season_and_block"}


def test_planting_window_and_stage_are_ranges():
    as_of = START + timedelta(days=100)
    p = stages.planting(features.clip(series(), START, as_of), START, as_of)
    assert p["from"] <= START + timedelta(days=30) <= p["to"] and p["from"] < p["to"]
    st = stages.stage(p, as_of)
    assert "reproductive" in st["candidates"] and st["dat_range"][0] < st["dat_range"][1]
    flat = series().assign(vh_db=-15.0, evi=0.3, lswi=0.0)
    assert stages.stage(stages.planting(flat, START, as_of), as_of)["stage"] == "insufficient_evidence"


def event_scenes(vv, vh, base=4):
    days = [date(2020, 11, 20) - timedelta(days=12 * i) for i in range(base, 0, -1)]
    rows = [(d, -9.0, -15.0) for d in days] + [(date(2020, 11, 20) + timedelta(days=12 * i), a, b)
                                               for i, (a, b) in enumerate(zip(vv, vh, strict=True))]
    df = pd.DataFrame(rows, columns=["date", "vv_db", "vh_db"]).assign(
        source="sentinel1_grd", usable=True, valid_fraction=1.0, orbit_pass="DESCENDING", relative_orbit=19)
    return flood.scenes(df, date(2020, 11, 20), date(2020, 12, 20))


STAGE = {"stage": "vegetative", "candidates": {"vegetative": 1.0}, "dat_range": [20, 40]}
RAIN = {"heavy": "yes"}


def test_submergence_duration_and_depth_are_bounded_by_what_was_seen():
    sc, _ = event_scenes([-18, -17, -9], [-25, -24, -15])
    assert flood.classify(sc, RAIN, STAGE, None)[0] == "possible_harmful_submergence"
    # Wet on 20 Nov and 2 Dec; dry on 8 Nov (before the event) and 14 Dec.
    assert (flood.duration(sc)["min_days"], flood.duration(sc)["max_days"]) == (12, 36)
    sc, _ = event_scenes([-9, -18], [-15, -25])
    assert flood.duration(sc)["min_days"] == 0 and flood.duration(sc)["max_days"] is None  # no dry pass afterwards
    d = flood.depth({"open_water"}, STAGE)
    assert d["min_cm"] == 30 and d["max_cm"] is None
    unknown = {"stage": "insufficient_evidence", "candidates": {}, "dat_range": None}
    assert flood.depth({"open_water"}, unknown)["min_cm"] is None
    assert flood.depth({"no_signal"}, STAGE)["reason"] == "no_water_signal"


def test_routine_water_is_not_called_harmful():
    young = {"stage": "establishment", "candidates": {"establishment": 1.0}, "dat_range": [0, 10]}
    sc, _ = event_scenes([-18, -18], [-25, -25])
    assert flood.classify(sc, {"heavy": "no"}, young, None)[0] == "routine_flooding_likely"
    sc, _ = event_scenes([-9, -9], [-15, -15])
    assert flood.classify(sc, RAIN, STAGE, None, 0.4)[0] == "partial_water_signal"
    assert flood.classify(sc, RAIN, STAGE, None, 0.1)[0] == "no_signal_at_overpass"
    sc, _ = event_scenes([-5, -9], [-14, -15])
    assert flood.classify(sc, {"heavy": "no"}, STAGE, None)[0] == "routine_irrigation_likely"
    assert flood.classify(sc, RAIN, STAGE, {"water_occurrence": 80})[0] == "usual_water_area"
    sc, notes = event_scenes([-18], [-25], base=2)
    assert not sc and notes and flood.classify(sc, RAIN, STAGE, None)[0] == "insufficient_evidence"


def test_anomaly_needs_references_and_names_no_cause():
    as_of, plant = START + timedelta(days=95), START + timedelta(days=30)

    def past(n):
        out = []
        for i in range(1, n + 1):
            st = date(2020 - i, 9, 1)
            out.append({"label": str(i), "df": series(start=st), "planting": st + timedelta(days=30),
                        "year": 2020 - i, "current_year": 2020})
        return out

    weak = series().assign(ndvi=lambda d: d.ndvi * 0.4)
    r = stress.assess(features.clip(weak, START, as_of), as_of, plant, past(4), [])
    assert r["condition"] == "vegetation_below_reference" and r["cause"] == "not_determined"
    assert r["history"]["ndvi"]["status"] == "anomaly_low" and r["history"]["vh_db"]["status"] == "within_range"
    r = stress.assess(features.clip(weak, START, as_of), as_of, plant, past(2), [])
    assert r["condition"] == "insufficient_evidence"
    # Without a transplanting estimate the seasons only match by date: listed, but not decisive.
    r = stress.assess(features.clip(weak, START, as_of), as_of, None, past(4), [])
    assert r["alignment"].startswith("calendar") and r["condition"] == "insufficient_evidence"


# --- database ----------------------------------------------------------------

@pytest.fixture
def area(session, region):
    a = runner.add_test_area(session, "TEST-INTEL-01", region.code, square(0.001, 0.001), "synthetic")
    run = runner.start_run(session, a, {})
    for i, r in enumerate(series().to_dict("records")):
        v = {k: None if pd.isna(r.get(k)) else r[k] for k in ("ndvi", "evi", "lswi", "ndwi", "vv_db", "vh_db",
                                                             "orbit_pass", "relative_orbit")}
        session.add(SatelliteObservation(
            area_id=a.id, run_id=run.id, config_id=run.config_id, source=r["source"], scene_id=f"SYN{i}",
            acquired_at=pd.Timestamp(r["date"], tz="UTC") + pd.Timedelta(hours=5), valid_pixels=10,
            expected_pixels=10, valid_fraction=1, usable=True, quality_flags=[], details={"dataset": "synthetic"}, **v))
    session.flush()
    return a


def test_fingerprint_versions_and_freezing(session, area):
    e = FloodEvent(code="SYN-EVENT", name="synthetic", period_start=date(2020, 12, 20), period_end=date(2020, 12, 25),
                   summary="synthetic", sources=[])
    session.add(e)
    session.flush()
    f = service.store_fingerprint(session, area, "samba", "2020-21", e.period_start, e)
    assert f.as_of == date(2020, 12, 19) and f.frozen_for_event_id == e.id
    assert max(x["date"] for x in f.content["curve"]["radar"]) <= "2020-12-19"
    assert service.store_fingerprint(session, area, "samba", "2020-21", e.period_start, e).id == f.id
    x = service.assess_exposure(session, area, e, None)
    assert x.fingerprint_id == f.id and x.depth_min_cm is None
    with pytest.raises(Exception, match="never updated"), session.begin_nested():
        session.execute(text("update intelligence.fingerprints set crop_class = 'paddy' where id = :i"), {"i": f.id})
    with pytest.raises(ValueError):
        service.store_fingerprint(session, area, "samba", "2020-21", START)


def test_api_reads_results_and_hides_withdrawn_fields(client, session, area):
    f = service.store_fingerprint(session, area, "samba", "2020-21", START + timedelta(days=100))
    h = {"X-API-Key": "test-viewer"}
    got = client.get("/areas/TEST-INTEL-01/fingerprints", headers=h).json()
    assert got[0]["as_of"] == "2020-12-10" and "test_geometry_not_a_genuine_field" in got[0]["quality_flags"]
    assert client.get(f"/fingerprints/{f.id}", headers=h).json()["content"]["curve"]["radar"]
    assert client.get("/areas/TEST-INTEL-01/flood-exposure", headers=h).json() == []
    assert client.get("/areas/NOPE/fingerprints", headers=h).status_code == 404
    assert client.get("/areas/TEST-INTEL-01/fingerprints", headers={"X-API-Key": "wrong"}).status_code in (401, 403)
