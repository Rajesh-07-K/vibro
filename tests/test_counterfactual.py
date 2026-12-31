"""Phase 4 rules. Curves here are invented to exercise the code; they are never results."""
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from sqlalchemy import text
from test_intelligence import START, area, series  # noqa: F401
from vibro.counterfactual import attribution, config, engine, indicator, intervals, methods, service, simulation
from vibro.models import CounterfactualPoint, CounterfactualRun, Experiment, Fingerprint, FloodEvent, FloodExposure
from vibro.models import ModelVersion as Model

K, H = config.load()["indicator"]["pre_bins"], config.load()["indicator"]["post_bins"]
X = np.arange(K + H)
CAL = {"summary": (-1.0, 1.0), "bins": [(-1.0, 1.0)] * H, "groups": 40}


def growth(late=0.0, level=1.0):
    return np.clip(level * np.exp(-(((X - 7 - late) / 4.5) ** 2)), 0, 1)


def rec(uid, y, **kw):
    return {"uid": uid, "y": np.array(y, float), "s": np.full(K + H, 0.05), "planting": date(2020, 10, 1),
            "elevation_m": 5.0, "rain_pre": 300.0, "crop_class": "paddy", "not_clean": [], **kw}


def controls(n=12, **kw):
    return pd.DataFrame([rec(f"C{i}", growth(0.1 * (i % 5) - 0.2, 0.85 + 0.01 * i), **kw) for i in range(n)])


def past(n=3):
    return [{"season_year": str(i), "y": growth(0.1 * i), "calendar_y": growth(0.1 * i), "clean": True,
             "rain_pre": 300.0, "aligned_by": "calendar"} for i in range(n)]


def test_bins_never_mix_before_and_after_and_gaps_stay_empty():
    e = date(2020, 11, 20)
    obs = pd.DataFrame({"date": [e - timedelta(days=1), e, e + timedelta(days=40)], "value": [0.2, 0.9, 0.5],
                        "sigma": 0.05, "source": ["optical", "optical", "radar"]})
    y, _ = indicator.binned(obs, e)
    assert (y[K - 1], y[K], y[K + 3]) == pytest.approx((0.2, 0.9, 0.5)) and np.isfinite(y).sum() == 3
    y, _ = indicator.binned(obs, e, {e + timedelta(days=40)})  # water on the field hides the canopy from radar
    assert np.isnan(y[K + 3])


def test_radar_only_values_carry_a_larger_error():
    model = {"beta": [0.5, 0.2, 0.1, 0, 0, 0], "sigma": 0.25}
    d = indicator.observations(series(), model)
    assert d.groupby("source").sigma.first().to_dict() == {"optical": 0.05, "radar": 0.25}
    assert d.value.between(0, 1).all()


def test_no_method_reads_the_target_after_the_event():
    t, p = rec("T", growth(0.1, 0.8)), controls()
    spoiled = t | {"y": np.where(X >= K, 0.0, t["y"])}
    a, b = methods.predict_all(t, p, past()), methods.predict_all(spoiled, p, past())
    for m in engine.ALL:
        np.testing.assert_allclose(a["curves"][m], b["curves"][m], err_msg=m)
    assert a["weights"] == b["weights"]


def test_expected_curve_starts_from_the_real_condition():
    t = rec("T", growth(level=0.6))  # already poor before the event, and unchanged by it
    r = methods.predict_all(t, controls(), past())
    y = r["curves"]["ensemble"]
    assert abs(y[K] - t["y"][K]) < 0.12 < r["reference"][K] - y[K]
    assert abs(sum(r["weights"].values()) - 1) < 0.01


def test_anchor_decay_of_the_record_is_used():
    t = rec("T", growth(level=0.6))
    a, b = (methods.predict_all(t | {"decay": d}, controls(), past())["curves"]["matched_fields"] for d in (0.5, 1.0))
    assert (b[K + 1:K + 3] < a[K + 1:K + 3] - 0.02).all()  # without decay the poor start lasts


def test_only_dates_near_tested_ones_count():
    eng = {"tested_on": {"11-15": 0, "12-10": 60, "01-05": 200}, "config": config.load()}
    got = [service.date_tested(d, eng) for d in (date(2025, 11, 10), date(2025, 11, 26), date(2025, 12, 30))]
    assert got == [False, True, True]


def test_exposed_uncertain_and_different_fields_are_not_controls():
    p = pd.concat([controls(6), controls(3, not_clean=["water_signal_at_event"]).assign(uid=["W1", "W2", "W3"]),
                   controls(2, crop_class="insufficient_evidence").assign(uid=["Q1", "Q2"]),
                   controls(2, planting=date(2020, 11, 5)).assign(uid=["L1", "L2"])], ignore_index=True)
    r = methods.predict_all(rec("T", growth()), p, [])
    assert {w["uid"] for w in r["matched"]["weights"]} <= {f"C{i}" for i in range(6)}
    assert r["excluded"]["exposed_or_uncertain"] == 3 and r["excluded"]["not_identified_as_paddy"] == 2
    assert r["excluded"]["restrictions"]["planting_period"] == 2
    assert r["excluded"]["restrictions"]["variety"] == "not_recorded"
    few = methods.predict_all(rec("T", growth()), p.iloc[:3], [])
    assert few["matched"]["reason"] == "too_few_comparable_unaffected_fields"
    assert np.isnan(few["curves"]["ensemble"]).all()


def test_dtw_allows_one_step_only():
    y, p = np.array([0, 0, 1, 1, 1.0]), np.ones(5)
    d = np.array([[0, 1, 1, 1, 1], [1, 1, 1, 1, 1], [0, 0, 1, 1, 1.0]])
    a, b, c = methods.dtw(y, d, p, 1)
    assert a == 0 and c == 0 and b > 0.1
    assert methods.dtw(y, d, p, 0)[0] > 0


def test_conformal_limits_weigh_groups_not_fields():
    rng = np.random.default_rng(0)
    g = np.repeat(np.arange(60), 5)
    z = rng.normal(size=60)[g] + 0.1 * rng.normal(size=300)
    lo, hi = intervals.quantiles(z, g, 0.9)
    new = rng.normal(size=4000)
    assert 0.85 <= np.mean((new >= lo) & (new <= hi)) <= 0.99
    assert intervals.quantiles(z[:25], g[:25], 0.9) == (-np.inf, np.inf)  # five groups cannot support 90%


def decide(y, status="possible_harmful_submergence", fraction=1.0, **kw):
    e, s = growth(), np.full(K + H, 0.05)
    x = {"status": status, "exposed_fraction": fraction}
    d = attribution.deficits(np.array(y), s, e, e, CAL, x)
    p = {"matched": {"reason": None}, "historical": {"reason": None}, "backtest_rmse": {"matched_fields": 0.03},
         "excluded": {"usable_controls": 20}}
    return d, attribution.judge({"crop_class": "paddy", "exposure": x, "prediction": p, "method": "ensemble",
                                 "deficits": d, "optical_before": 5, "optical_after": 3,
                                 "engine": {"placebo_passed": True, "method": "ensemble"}, "date_tested": True} | kw)


def test_deficit_parts_add_up_and_respect_the_water_evidence():
    y = growth() - np.where(X >= K, 0.3, 0.0)
    d, v = decide(y)
    assert v["verdict"] == "experimental_deficit" and d["attributed"]["value"] == pytest.approx(0.3, abs=0.01)
    d, _ = decide(y, fraction=0.2)
    assert d["attributed"]["value"] < 0.2 and d["unexplained"] > 0.1  # one fifth of the pixels cannot explain it all
    assert d["attributed"]["value"] + d["unexplained"] == pytest.approx(0.3, abs=0.01)
    d, v = decide(y, status="no_signal_at_overpass")
    assert v["verdict"] == "cannot_tell" and d["attributed"]["value"] == 0
    rising = growth() - np.where(X >= K, 0.4 * 0.5 ** np.maximum(X - K, 0), 0)
    assert decide(rising)[0]["recovery"]["recovered_share"] > 0.8


@pytest.mark.parametrize(("change", "reason"), [
    ({"crop_class": "insufficient_evidence"}, "crop_not_identified_as_paddy"),
    ({"engine": {"placebo_passed": False, "method": "ensemble"}}, "placebo_validation_failed"),
    ({"date_tested": False}, "no_placebo_validation_for_this_time_of_season"),
    ({"optical_after": 0}, "too_few_optical_observations"),
    ({"status": "water_signal_crop_stage_unclear"},
     "exposure_evidence_unreliable_water_signal_crop_stage_unclear")])
def test_abstains_and_asks_for_inspection(change, reason):
    _, v = decide(growth() - np.where(X >= K, 0.3, 0.0), **change)
    assert v["answer"] == "Cannot tell" and reason in v["reasons"] and "inspection" in v["recommendation"]
    assert decide(growth())[1]["verdict"] == "no_deficit_beyond_uncertainty"


def test_tuning_and_testing_share_no_zone_or_season():
    e = config.load()["experiments"]
    assert not set(e["tune_zones"]) & set(e["test_zones"]) and max(e["tune_seasons"]) < min(e["test_seasons"])
    assert set(e["tune_zones"]) | set(e["test_zones"]) == set(config.load()["panel"]["zones"])


def test_simulation_is_blocked_without_local_parameters():
    st = simulation.status()
    assert st["status"] == "blocked" and "no_validated_local_paddy_parameters" in st["missing"]
    with pytest.raises(simulation.Blocked):
        simulation.expected(None, 0, 0, 0, [], START)


def test_runs_are_stored_versioned_and_served(session, client, area, monkeypatch):  # noqa: F811
    h = {"X-API-Key": "test-viewer"}
    ev = FloodEvent(code="SYN-EVENT-41", name="synthetic", period_start=START, period_end=START, summary="synthetic",
                    sources=[])
    m = Model(name=service.NAME, version=901, path="x", sha256="0" * 64, dataset_sha256="0" * 64, config_id="x",
              metrics={}, details={"run_name": "x"})
    session.add_all([ev, m])
    session.flush()
    fp = Fingerprint(area_id=area.id, season="samba", season_year="2020-21", as_of=START, version=1, crop_class="paddy",
                     growth_stage="uncertain", condition="x", content={}, sha256="0" * 64)
    session.add(fp)
    session.flush()
    x = FloodExposure(area_id=area.id, event_id=ev.id, fingerprint_id=fp.id, version=1, status="x", confidence="low",
                      evidence={}, config_id="x", sha256="0" * 64)
    session.add(x)
    session.add(Experiment(model_version_id=m.id, name="syn", is_synthetic=True, description="x", metrics={}))
    session.flush()
    d, v = decide(growth() - np.where(X >= K, 0.3, 0.0), engine={"placebo_passed": False, "method": "x"})
    points = [{"period": int(i - K), "starts_on": START, "observed": np.nan, "observed_error": np.nan, "expected": 0.5,
               "lower": 0.4, "upper": 0.6, "reference": 0.5, "methods": {}} for i in X]
    monkeypatch.setattr(service, "selected", lambda s: (m, {}))
    monkeypatch.setattr(service, "estimate", lambda *a: (
        {"decision": v, "deficits": d, "method": "ensemble"}, points, x))
    r = service.run(session, area, ev)
    assert service.run(session, area, ev).id == r.id and r.version == 1
    assert r.verdict == "cannot_tell" and r.attributed is None  # the number is kept only as experimental working
    assert r.content["deficits"]["attributed"]["value"] > 0
    assert session.query(CounterfactualPoint).filter_by(run_id=r.id).count() == K + H
    got = client.get(f"/areas/{area.code}/counterfactuals", headers=h).json()[0]
    assert got["answer"] == "Cannot tell" and got["attributed_deficit"] is None
    full = client.get(f"/counterfactuals/{r.id}", headers=h).json()
    assert len(full["curve"]) == K + H and full["curve"][0]["observed"] is None
    assert any(e["is_synthetic"] for e in client.get("/experiments", headers=h).json())
    with pytest.raises(Exception, match="never updated"), session.begin_nested():
        session.execute(text("update intelligence.counterfactual_runs set verdict = 'experimental_deficit'"))
    assert session.get(CounterfactualRun, r.id)
