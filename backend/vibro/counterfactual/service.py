"""Build and register an engine version, and run it for one stored area and event. Results are versioned."""
from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta

import numpy as np
import pandas as pd
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..config import ROOT
from ..intelligence import config as icfg
from ..intelligence import crop
from ..intelligence import service as phase3
from ..intelligence.train import TRACKING
from ..models import (
    Area,
    AreaKind,
    CounterfactualPoint,
    CounterfactualRun,
    Experiment,
    Field,
    Fingerprint,
    FloodEvent,
    FloodExposure,
    ModelVersion,
)
from ..registry import NotFound
from . import attribution, config, engine, frames, intervals, methods, panel, simulation

NAME = "counterfactual_engine"
DECAYS = (0.5, 0.7, 0.85, 1.0)


def classifier(s: Session) -> tuple[tuple, ModelVersion]:
    mv = phase3.selected_model(s)
    if mv is None:
        raise NotFound("no paddy classifier is registered; run scripts/intelligence.py train")
    return crop.load(ROOT / mv.path, mv.sha256), mv


def selected(s: Session) -> tuple[ModelVersion, dict]:
    m = s.scalar(select(ModelVersion).where(ModelVersion.name == NAME, ModelVersion.selected))
    if m is None:
        raise NotFound("no counterfactual engine is registered; run scripts/counterfactual.py build")
    raw = (ROOT / m.path).read_bytes()
    if hashlib.sha256(raw).hexdigest() != m.sha256:
        raise ValueError(f"{m.path} does not match its registered hash")
    return m, json.loads(raw)


# --- building ----------------------------------------------------------------

def _settings_id() -> str:
    return config.config_id(*sorted(set(config.load()) - {"version"}))


def build(s: Session, log=print) -> dict:
    """Tune on one half of the zones and earlier seasons, test on the other half and later seasons, register."""
    import mlflow

    e, level = config.load()["experiments"], config.load()["interval"]["level"]
    clf, mv = classifier(s)
    radar = engine.radar_model(panel.squares())
    log(f"radar relation: {radar['pairs']} pairs, error {radar['sigma']:.3f}")
    pool = engine.Pool(radar, clf, mv.sha256)
    grid = {}
    for d in DECAYS:
        grid[d] = engine.placebo_cases(pool, e["tune_zones"], e["tune_seasons"], d)
        log(f"tuning, anchor decay {d}: {len(grid[d])} cases")
    # Decay is judged on the methods it affects, on cases both can answer.
    score = {d: np.mean([v["common_mae"] for v in engine.compare(c, methods.MEMBERS).values()])
             for d, c in grid.items()}
    decay = min(score, key=score.get)
    tune = grid[decay]
    tuning = engine.compare(tune)
    method = min(tuning, key=lambda m: tuning[m]["common_mae"])  # a simple baseline wins if it is better
    test = engine.placebo_cases(pool, e["test_zones"], e["test_seasons"], decay)
    survey = engine.survey_cases(radar, clf, decay)
    log(f"test: {len(test)} cases, surveyed paddy abroad: {len(survey)} cases, method {method}")
    order = sorted(tuning, key=lambda m: tuning[m]["common_mae"])
    cals = {}
    for m in order:
        x = engine.with_expected(tune, m)
        cals[m] = {"all": intervals.calibrate(x, level)}
        for sy in sorted({c["season"] for c in x}):  # an event is never judged with scores from its own season
            cals[m][sy] = intervals.calibrate([c for c in x if c["season"] != sy], level)
    cal = cals[method]
    tested = engine.with_expected(test, method)
    plac = engine.placebo(tested, cal["all"])
    rate = plac["false_attribution"]
    passed = bool(rate["n"] and rate["ci95"][1] <= e["target_false_attribution"])
    # Answered test cases per artificial date: the engine may only be trusted around dates that were really tested.
    tested_on = {md: sum(c["event"].endswith(md) and bool(np.isfinite(engine.errors([c], method)[0])) for c in tested)
                 for md in e["event_month_days"]}
    stressed = engine.with_expected(engine.placebo_cases(
        pool, e["test_zones"], e["test_seasons"], decay, e["pre_existing_stress"]), method)
    tuned_on = {md: sum(c["event"].endswith(md) for c in tune) for md in e["event_month_days"]}
    # Each method gets its own calibration, so that the comparison of intervals is fair.
    by_method = {}
    for m in tuning:
        x = engine.placebo(engine.with_expected(test, m), cals[m]["all"])
        by_method[m] = {k: x[k] for k in ("answered", "false_attribution", "summary_coverage", "median_width")}
    abroad_methods = [m for m in engine.ALL if m not in ("seasonal_average", "historical_season")]
    abroad = engine.with_expected(survey, method if method in abroad_methods else "matched_fields")
    results = {
        "method_comparison": (False, "Error of every method on artificial events at undisturbed squares", {
            "tuning": tuning, "test": engine.compare(test), "test_intervals": by_method,
            "decay_scores": {str(k): round(float(v), 4) for k, v in score.items()}}),
        "placebo_test": (False, "False attribution and interval coverage in other zones and later seasons", plac | {
            "answered_by_date": tested_on, "tuning_cases_by_date": tuned_on,
            "target": e["target_false_attribution"], "passed": passed,
            "rule": "upper end of the 95% interval of the false-attribution rate must not exceed the target"}),
        "surveyed_paddy_abroad": (False, "Same engine and calibration on field-surveyed paddy, artificial events", {
            "methods": engine.compare(survey, abroad_methods), "method_used": abroad_methods and (
                method if method in abroad_methods else "matched_fields"),
            "placebo": engine.placebo(abroad, cal["all"])}),
        "hidden_deficit_synthetic": (True, "Known deficits subtracted from genuine undisturbed curves",
                                     engine.hidden(tested, cal["all"])),
        "pre_existing_stress_synthetic": (True, "Whole curve lowered before and after an artificial event: nothing "
                                                "should be attributed to it", {
            "lowered_by": e["pre_existing_stress"], **{k: v for k, v in engine.placebo(stressed, cal["all"]).items()
                                                      if k in ("cases", "answered", "false_attribution")},
            "error": engine.compare(stressed, [method])}),
    }
    v = (s.scalar(select(func.max(ModelVersion.version)).where(ModelVersion.name == NAME)) or 0) + 1
    folder = config.OUT / "engines" / f"{NAME}_v{v}"
    folder.mkdir(parents=True, exist_ok=True)
    data = {"radar": radar, "decay": decay, "method": method, "order": order, "calibration": cals,
            "placebo_passed": passed,
            "tested_on": tested_on, "classifier_sha256": mv.sha256, "config": config.load()}
    raw = json.dumps(data, indent=1).encode()  # json writes unbounded limits as Infinity and reads them back
    (folder / "engine.json").write_bytes(raw)
    (folder / "experiments.json").write_text(json.dumps({k: x[2] for k, x in results.items()}, indent=1),
                                             encoding="utf-8")
    sha = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(panel._root().glob("*.parquet")))).hexdigest()
    mlflow.set_tracking_uri(TRACKING)
    if mlflow.get_experiment_by_name("vibro-counterfactual") is None:
        mlflow.create_experiment("vibro-counterfactual", artifact_location=(ROOT / "mlruns").as_uri())
    mlflow.set_experiment("vibro-counterfactual")
    with mlflow.start_run(run_name=f"{NAME}_v{v}") as r:
        mlflow.log_params({"method": method, "decay": decay, "radar_error": round(radar["sigma"], 4),
                           "dataset_sha256": sha, "config_id": _settings_id(),
                           "classifier_version": mv.version, "placebo_passed": passed})
        for m, x in results["method_comparison"][2]["test"].items():
            mlflow.log_metrics({f"test.{m}.mae": x["mae"], f"test.{m}.rmse": x["rmse"]})
        if rate["n"]:
            mlflow.log_metrics({"placebo.false_attribution": rate["rate"],
                                "placebo.false_attribution_upper95": rate["ci95"][1],
                                "coverage.summary": plac["summary_coverage"]["rate"],
                                "coverage.curve": plac["curve_coverage"]["rate"]})
        for k, x in results["hidden_deficit_synthetic"][2].items():
            mlflow.log_metrics({f"synthetic_{k}.mae": x["mae"], f"synthetic_{k}.rmse": x["rmse"],
                                f"synthetic_{k}.detected": x["detected"]["rate"]})
        mlflow.log_artifacts(str(folder))
    s.execute(update(ModelVersion).where(ModelVersion.name == NAME).values(selected=False))
    row = ModelVersion(name=NAME, version=v, path=(folder / "engine.json").relative_to(ROOT).as_posix(), selected=True,
                       sha256=hashlib.sha256(raw).hexdigest(), dataset_sha256=sha,
                       config_id=_settings_id(), mlflow_run_id=r.info.run_id,
                       metrics={"placebo_passed": passed, "false_attribution": rate},
                       details={"run_name": f"{method}, decay {decay}", "method": method,
                                "note": "tested on experimental squares; not validated on genuine delta fields"})
    s.add(row)
    s.flush()
    s.add_all(Experiment(model_version_id=row.id, name=k, is_synthetic=x[0], description=x[1], metrics=_json(x[2]))
              for k, x in results.items())
    s.flush()
    return {"version": v, "method": method, "decay": decay, "passed": passed} | {k: x[2] for k, x in results.items()}


def _json(x):
    """Plain JSON; numbers that are missing or unbounded become null."""
    if isinstance(x, dict):
        return {str(k): _json(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, np.ndarray)):
        return [_json(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return round(float(x), 5) if np.isfinite(x) else None
    return x.item() if isinstance(x, np.generic) else x


# --- one area and event ------------------------------------------------------

def _target(s: Session, area: Area, fp: Fingerprint, event: FloodEvent, eng: dict, clf) -> dict:
    start = icfg.feature_start(fp.season.value, fp.season_year)
    c = eng["config"]["indicator"]
    end = event.period_start + timedelta(days=c["bin_days"] * c["post_bins"])
    first = min(start, event.period_start - timedelta(days=icfg.load()["flood"]["baseline_days"]))
    df = phase3.observations(s, area, first, end)
    w = phase3.weather(s, area, first, end).get("era5_land", pd.DataFrame(columns=["date", "rainfall_mm"]))
    season = phase3._declared(s, area, fp.season.value, fp.season_year)
    t = frames.record(df, w, start, event.period_start, event.period_end, eng["radar"], clf,
                      season.planting_date if season else None)
    t |= {"uid": area.code, "decay": eng["decay"], "crop_class": "paddy" if season and season.crop.lower() == "paddy"
          else fp.crop_class, "elevation_m": (area.terrain or {}).get("elevation_mean_m", np.nan)}
    if area.kind is AreaKind.field:
        f = s.get(Field, area.field_id)
        t |= {"variety": season.variety if season else None,
              "irrigation": None if f.irrigation.value == "unknown" else f.irrigation.value}
    return t


def _past(s: Session, area: Area, fp: Fingerprint, event: FloodEvent, t: dict, eng: dict, clf) -> list[dict]:
    from ..intelligence import stages
    from . import indicator

    out, n = [], icfg.load()["features"]["window_days"]
    for by in range(-10, 0):
        sy = phase3._shift(fp.season_year, by)
        a = icfg.feature_start(fp.season.value, sy)
        df = phase3.observations(s, area, a, a + timedelta(days=n))
        if df.empty:
            continue
        w = phase3.weather(s, area, a, a + timedelta(days=n)).get("era5_land")
        if w is None:
            continue
        e = engine.shift_years(event.period_start, by)
        rec = frames.record(df, w, a, e, engine.shift_years(event.period_end, by), eng["radar"], clf)
        out.append(engine.past_season(t, sy, indicator.observations(df, eng["radar"]),
                                      stages.planting(df, a, a + timedelta(days=n))["estimate"], e, by, rec))
    return out


def date_tested(day: date, eng: dict) -> bool:
    c = eng["config"]["attribution"]
    for md, n in eng["tested_on"].items():
        month, dom = (int(x) for x in md.split("-"))
        near = min(abs((day - date(day.year + i, month, dom)).days) for i in (-1, 0, 1))
        if n >= c["min_placebo_cases"] and near <= c["max_days_from_tested_date"]:
            return True
    return False


def estimate(s: Session, area: Area, event: FloodEvent) -> tuple[dict, list[dict], FloodExposure]:
    """Everything for one run, computed but not stored."""
    x = s.scalar(select(FloodExposure).where(FloodExposure.area_id == area.id, FloodExposure.event_id == event.id)
                 .order_by(FloodExposure.version.desc()).limit(1))
    if x is None:
        raise NotFound(f"no flood exposure of {area.code} for {event.code}; run scripts/intelligence.py exposure")
    fp = s.get(Fingerprint, x.fingerprint_id)
    mv, eng = selected(s)
    clf, cm = classifier(s)
    if cm.sha256 != eng["classifier_sha256"] or eng["config"] != config.load():
        raise ValueError("settings or classifier changed after the engine was built; build a new engine version")
    t = _target(s, area, fp, event, eng, clf)
    pool = pd.DataFrame()
    p = config.load()["panel"]
    if fp.season.value == p["season"] and fp.season_year in p["season_years"]:
        pool = engine.Pool(eng["radar"], clf, cm.sha256).frame(fp.season_year, event.period_start, event.period_end)
    past = _past(s, area, fp, event, t, eng, clf)
    r = methods.predict_all(t, pool, past) if len(pool) else None
    if r is None:
        raise ValueError(f"no comparison squares cover {fp.season.value} {fp.season_year}")
    clean, _ = methods.clean_controls(pool)
    r["excluded"]["usable_controls"] = len(clean)
    k = eng["config"]["indicator"]["pre_bins"]
    # Without controls the next best method still draws a curve, but the answer then stays "Cannot tell".
    method = next((m for m in eng["order"] if np.isfinite(r["curves"][m][k:]).any()), eng["method"])
    cal = eng["calibration"][method].get(fp.season_year, eng["calibration"][method]["all"])
    y, sd, exp = t["y"], t["s"], r["curves"][method]
    exposure = {"status": x.status, "confidence": x.confidence, "version": x.version,
                "exposed_fraction": (x.evidence.get("pixels") or {}).get("exposed_fraction"),
                "duration_days": [x.duration_min_days, x.duration_max_days],
                "depth_cm": [x.depth_min_cm, x.depth_max_cm], "stage": fp.growth_stage}
    d = attribution.deficits(y, sd, exp, r["reference"], cal, exposure)
    inp = {"crop_class": t["crop_class"], "exposure": exposure, "prediction": r, "method": method, "deficits": d,
           "optical_before": int(t["optical"][:k].sum()), "optical_after": int(t["optical"][k:].sum()), "engine": eng,
           "date_tested": date_tested(event.period_start, eng)}
    decision = attribution.judge(inp)
    lo, hi = intervals.band(exp, sd, cal)
    step = eng["config"]["indicator"]["bin_days"]
    points = [{"period": b - k, "starts_on": event.period_start + timedelta(days=(b - k) * step), "observed": y[b],
               "observed_error": sd[b], "expected": exp[b] if b >= k else np.nan, "lower": lo[b], "upper": hi[b],
               "reference": r["reference"][b],
               "methods": {m: _json(v[b]) for m, v in r["curves"].items()}} for b in range(len(y))]
    content = _json({
        "schema": 1, "area": {"code": area.code, "kind": area.kind.value,
                              "experimental": area.kind is not AreaKind.field},
        "event": {"code": event.code, "status": event.status.value}, "decision": decision, "deficits": d,
        "exposure": exposure, "method": method, "engine_method": eng["method"],
        "matched_fields": r["matched"], "historical": r["historical"],
        "excluded_controls": r["excluded"], "backtest_rmse": r["backtest_rmse"], "ensemble_weights": r["weights"],
        "reference_basis": r["reference_basis"], "optical_periods": [inp["optical_before"], inp["optical_after"]],
        "simulation": simulation.status(), "interval_level": eng["config"]["interval"]["level"],
        "calibration_groups": cal["groups"], "engine_version": mv.version, "fingerprint_sha256": fp.sha256})
    return content, points, x


def run(s: Session, area: Area, event: FloodEvent) -> CounterfactualRun:
    content, points, x = estimate(s, area, event)
    mv, _ = selected(s)
    points = [p | {k: _json(p[k]) for k in ("observed", "observed_error", "expected", "lower", "upper", "reference")}
              for p in points]
    raw = json.dumps([content, points], sort_keys=True, default=str)
    sha, c = hashlib.sha256(raw.encode()).hexdigest(), CounterfactualRun
    where = (c.area_id == area.id, c.event_id == event.id)
    same = s.scalar(select(c).where(*where, c.sha256 == sha))
    if same:
        return same
    v = (s.scalar(select(func.max(c.version)).where(*where)) or 0) + 1
    d, verdict = content["deficits"], content["decision"]["verdict"]
    # Without an answer the attributed number stays out of the result columns; the working is in `content`.
    att = (d["attributed"] or {}) if verdict != "cannot_tell" else {}
    row = c(area_id=area.id, event_id=event.id, fingerprint_id=x.fingerprint_id, flood_exposure_id=x.id,
            model_version_id=mv.id, version=v, method=content["method"], verdict=verdict,
            reasons=content["decision"]["reasons"], pre_existing=d["pre_existing"],
            total_after_event=d["total_after_event"], attributed=att.get("value"), attributed_lower=att.get("lower"),
            attributed_upper=att.get("upper"), unexplained=d["unexplained"] if att else None,
            recovered_share=(d["recovery"] or {}).get("recovered_share") if att else None, content=content, sha256=sha)
    s.add(row)
    s.flush()
    s.add_all(CounterfactualPoint(run_id=row.id, **p) for p in points)
    s.flush()
    return row
