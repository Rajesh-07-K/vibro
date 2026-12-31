"""Data preparation, tuning, and the experiments that decide how far the engine may be trusted.

Split: tuning and testing share neither a zone nor a season. Method choice, anchor decay, radar relation and conformal
scores use the tuning split only; every reported figure comes from the test split or from surveyed fields abroad.
"""
from __future__ import annotations

import hashlib
import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from ..intelligence import config as icfg
from ..intelligence import extract, stages
from ..pipeline import config as pcfg
from . import config, frames, indicator, intervals, methods, panel

ALL = (*methods.BASELINES, *methods.MEMBERS, "ensemble")


def event_dates(season_year: str) -> list[date]:
    y = int(season_year[:4])
    out = []
    for md in config.load()["experiments"]["event_month_days"]:
        m, d = (int(x) for x in md.split("-"))
        out.append(date(y + (m < 6), m, d))
    return out


def shift_years(d: date, n: int) -> date:
    return date(d.year + n, d.month, min(d.day, 28) if d.month == 2 else d.day)


def radar_model(squares: pd.DataFrame) -> dict:
    """Radar-to-canopy relation from genuine pairs in the tuning zones up to the last tuning season."""
    e, parts = config.load()["experiments"], []
    ids = set(squares[squares.zone.isin(e["tune_zones"])].uid)
    for sy in config.load()["panel"]["season_years"]:
        if sy <= max(e["tune_seasons"]):
            obs, _ = panel.load_season(sy)
            parts += [p for _, d in obs[obs.uid.isin(ids)].groupby("uid") if len(p := indicator.pairs(d))]
    return indicator.fit_radar(pd.concat(parts, ignore_index=True))


def _key(radar: dict, classifier_sha: str) -> str:
    """Changes with settings, code, the radar relation or the classifier."""
    from ..intelligence import features, flood

    code = b"".join(Path(m.__file__).read_bytes() for m in (frames, indicator, features, stages, flood))
    parts = [config.config_id("panel", "indicator"), icfg.config_id("features", "stages", "flood"),
             pcfg.satellite_config_id(), json.dumps(radar, sort_keys=True), classifier_sha,
             hashlib.sha256(code).hexdigest()]
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12]


class Pool:
    """Experimental squares with their records at any event date. Records are cached on disk."""

    def __init__(self, radar: dict, classifier: tuple, classifier_sha: str):
        self.squares = panel.squares().drop(columns="geometry")
        self.radar, self.classifier = radar, classifier
        self.dir = config.OUT / f"frames_{_key(radar, classifier_sha)}"
        self.dir.mkdir(parents=True, exist_ok=True)
        self._obs, self._raw = {}, {}

    def raw(self, sy: str):
        if sy not in self._raw:
            obs, w = panel.load_season(sy)
            self._raw = {sy: (dict(iter(obs.groupby("uid"))), dict(iter(w.groupby("uid"))))}  # one season in memory
        return self._raw[sy]

    def season(self, sy: str) -> dict:
        """Indicator observations and the transplanting estimate over a whole (finished) season, per square."""
        if sy not in self._obs:
            path = self.dir / f"season_{sy}.pkl"
            if not path.exists():
                (obs, _), (a, b) = self.raw(sy), panel.window(sy)
                pd.to_pickle({u: (indicator.observations(d, self.radar), stages.planting(d, a, b)["estimate"])
                              for u, d in obs.items()}, path)
            self._obs[sy] = pd.read_pickle(path)
        return self._obs[sy]

    def frame(self, sy: str, event: date, event_end: date) -> pd.DataFrame:
        path = self.dir / f"{sy}_{event}_{event_end}.pkl"
        if not path.exists():
            (obs, w), (start, _), rows = self.raw(sy), panel.window(sy), []
            for q in self.squares.to_dict("records"):
                if q["uid"] in obs:
                    rows.append(q | {"season_year": sy, "event": event, **frames.record(
                        obs[q["uid"]], w[q["uid"]], start, event, event_end, self.radar, self.classifier)})
            pd.to_pickle(pd.DataFrame(rows), path)
        return pd.read_pickle(path)

    def past(self, t: dict, sy: str, event: date, length: int) -> list[dict]:
        """Earlier seasons of one square."""
        out = []
        for old in config.load()["panel"]["season_years"]:
            if old >= sy:
                continue
            by = int(old[:4]) - int(sy[:4])
            e = shift_years(event, by)
            f = self._index(old, e, e + timedelta(days=length))
            if t["uid"] in f and t["uid"] in self.season(old):
                obs, planted = self.season(old)[t["uid"]]
                out.append(past_season(t, old, obs, planted, e, by, f[t["uid"]]))
        return out

    def _index(self, sy, e, e_end) -> dict:
        k = (sy, e, e_end)
        if k not in self._obs:
            self._obs[k] = {r["uid"]: r for r in self.frame(sy, e, e_end).to_dict("records")}
        return self._obs[k]


def past_season(t: dict, season_year: str, obs, planted, event: date, by: int, rec: dict) -> dict:
    """Bins of an earlier season, at the same calendar date and at the same crop age when both ages are known."""
    y, _ = indicator.binned(obs, event)
    shift, aligned = 0, "calendar"
    if t["planting"] is not None and planted is not None:
        d = (planted - shift_years(t["planting"], by)).days
        if abs(d) <= 45:
            shift, aligned = d, "days_after_transplanting"
    ys = indicator.binned(obs, event + timedelta(days=shift))[0] if shift else y
    wet = {"water_signal_at_event", "open_water_later", "no_radar_pass_with_baseline"} & set(rec["not_clean"])
    return {"season_year": season_year, "y": ys, "calendar_y": y, "clean": not wet, "rain_pre": rec["rain_pre"],
            "aligned_by": aligned}


def placebo_cases(pool: Pool, zones: list[str], seasons: list[str], decay: float, stress: float = 0.0) -> list[dict]:
    """Artificial events on undisturbed squares that look like paddy, with every method's prediction.

    `stress` (SYNTHETIC) lowers the whole target curve, before and after the event alike.
    """
    length, out = config.load()["experiments"]["event_length_days"], []
    for sy in seasons:
        for e in event_dates(sy):
            f = pool.frame(sy, e, e + timedelta(days=length))
            rows = f.to_dict("records")
            for t in rows:
                if t["zone"] not in zones or t["crop_class"] != "paddy" or frames.disturbed(t):
                    continue
                t["decay"] = decay
                if stress:
                    t["y"] = np.clip(t["y"] - stress, 0, 1)
                r = methods.predict_all(t, f[f.uid != t["uid"]], pool.past(t, sy, e, length))
                out.append(case(t, r, f"{t['zone']}|{sy}|{e}", t["zone"], sy, e))
    return out


def case(t, r, group, zone, season, e) -> dict:
    return {"uid": t["uid"], "group": group, "zone": zone, "season": season, "event": str(e), "y": t["y"], "s": t["s"],
            "optical": t["optical"], "curves": r["curves"], "reference": r["reference"],
            "backtest": r["backtest_rmse"], "controls": r["matched"]["controls"],
            "past_seasons": r["historical"]["seasons"] if "seasons" in r["historical"] else 0}


SURVEYS = ("LKA-maha-2021", "LKA-yala-2021", "MDG-wet-2018", "MDG-wet-2019", "IDN-dry-2023")


def survey_cases(radar: dict, classifier: tuple, decay: float) -> list[dict]:
    """The same artificial events on field-surveyed paddy abroad. One season each, so no historical member.

    The crop is known from the survey, so the classifier's opinion is not used here.
    """
    length, out = config.load()["experiments"]["event_length_days"], []
    for name in SURVEYS:
        fields, obs, rain = extract.load_set(name)
        fields = fields[fields.label == "paddy"]
        o, w = dict(iter(obs.groupby("uid"))), dict(iter(rain.groupby("uid")))
        start = date.fromisoformat(fields.window_start.iloc[0])
        for days in (75, 100):
            e, rows = start + timedelta(days=days), []
            for q in fields.itertuples():
                if q.uid in o and q.uid in w:
                    rec = frames.record(o[q.uid], w[q.uid], start, e, e + timedelta(days=length), radar, classifier)
                    rows.append({"uid": q.uid, "zone": q.block, **rec, "crop_class": "paddy", "decay": decay})
            f = pd.DataFrame(rows)
            for t in rows:
                if not frames.disturbed(t):
                    r = methods.predict_all(t, f[f.uid != t["uid"]], [])
                    out.append(case(t, r, f"{t['zone']}|{name}|{e}", name, name, e))
    return out


# --- scores ------------------------------------------------------------------

def with_expected(cases: list[dict], method: str) -> list[dict]:
    return [c | {"expected": c["curves"][method]} for c in cases]


def errors(cases: list[dict], method: str) -> np.ndarray:
    """Observed minus expected over the first periods, one value per case; NaN where the method has no answer."""
    return np.array([-intervals.summary(c["y"], c["s"], c["curves"][method])[0] for c in cases])


def grouped_mean(v: np.ndarray, groups: list[str]) -> float:
    """Every zone-season-date counts once, however many squares it has."""
    return float(pd.Series(v).groupby(np.array(groups)).mean().mean()) if len(v) else float("nan")


def compare(cases: list[dict], names=ALL) -> dict:
    """Mean absolute error of the mean level after the event: each method alone, and on cases all methods answered."""
    e = {m: errors(cases, m) for m in names}
    e = {m: v for m, v in e.items() if np.isfinite(v).any()}
    g = np.array([c["group"] for c in cases])
    both = np.all([np.isfinite(v) for v in e.values()], axis=0)
    out = {}
    for m, v in e.items():
        ok = np.isfinite(v)
        out[m] = {"cases": int(ok.sum()), "mae": round(grouped_mean(np.abs(v[ok]), g[ok]), 4),
                  "rmse": round(grouped_mean(v[ok] ** 2, g[ok]) ** 0.5, 4),
                  "bias": round(grouped_mean(v[ok], g[ok]), 4),
                  "common_cases": int(both.sum()), "common_mae": round(grouped_mean(np.abs(v[both]), g[both]), 4)}
    return out


def _bootstrap(v: np.ndarray, groups: np.ndarray, seed: int, n: int = 2000) -> list[float]:
    """95% interval of a share, resampling whole groups because neighbours are not independent."""
    m = pd.DataFrame({"v": v, "g": groups}).groupby("g").v.agg(["sum", "size"]).to_numpy(float)
    rng = np.random.default_rng(seed)
    i = rng.integers(0, len(m), (n, len(m)))
    r = m[i, 0].sum(1) / m[i, 1].sum(1)
    return [round(float(q), 4) for q in np.quantile(r, [0.025, 0.975])]


def share(v: np.ndarray, groups: np.ndarray) -> dict:
    v = np.asarray(v, float)
    if not len(v):
        return {"n": 0, "rate": None, "ci95": None, "groups": 0}
    return {"n": len(v), "rate": round(float(v.mean()), 4), "groups": len(set(groups)),
            "ci95": _bootstrap(v, np.asarray(groups), config.load()["experiments"]["seed"])}


def placebo(cases: list[dict], cal: dict) -> dict:
    """False attribution: a deficit is claimed although nothing happened. The exposure gate is deliberately ignored,
    because these fields have no water signal and the gate alone would hide every false claim."""
    d = [intervals.deficit(c["y"], c["s"], c["expected"], cal) for c in cases]
    ok = [i for i, x in enumerate(d) if x["value"] is not None]
    g = np.array([cases[i]["group"] for i in ok])
    claim = np.array([d[i]["lower"] > 0 for i in ok])
    inside = np.array([d[i]["lower"] <= 0 <= d[i]["upper"] for i in ok])
    bins, bg = [], []
    k = config.load()["indicator"]["pre_bins"]
    per = {}
    for c in cases:
        lo, hi = intervals.band(c["expected"], c["s"], cal)
        for b in range(k, len(lo)):
            # A period with too few calibration groups has no interval, and "0 to 1" must not count as coverage.
            if np.isfinite(cal["bins"][b - k]).all() and np.isfinite(lo[b]) and np.isfinite(c["y"][b]):
                hit = lo[b] - 1e-9 <= c["y"][b] <= hi[b] + 1e-9
                bins.append(hit)
                bg.append(c["group"])
                per.setdefault(b - k, []).append(hit)
    out = {"cases": len(cases), "answered": len(ok), "false_attribution": share(claim, g),
           "summary_coverage": share(inside, g), "curve_coverage": share(bins, bg),
           "coverage_by_period": {str(b): round(float(np.mean(v)), 3) for b, v in sorted(per.items())},
           "median_width": round(float(np.median([d[i]["upper"] - d[i]["lower"] for i in ok])), 3) if ok else None}
    out["periods_without_interval"] = [b for b, v in enumerate(cal["bins"]) if not np.isfinite(v).all()]
    for key in ("zone", "season", "event"):
        v = pd.Series(claim).groupby([cases[i][key] for i in ok]).agg(["mean", "size"])
        out[f"false_attribution_by_{key}"] = {str(a): [round(float(r["mean"]), 3), int(r["size"])]
                                              for a, r in v.iterrows()}
    return out


def hidden(cases: list[dict], cal: dict) -> dict:
    """SYNTHETIC: subtract a known deficit after an artificial event from genuine undisturbed curves and measure how
    well it is recovered. It is added to the indicator, so it does not test how real damage looks from space."""
    k, out = config.load()["indicator"]["pre_bins"], {}
    for size in (0.0, *config.load()["experiments"]["injected_deficits"]):
        est, true, claim, cover, g = [], [], [], [], []
        for c in cases:
            y = c["y"].copy()
            y[k:] = np.clip(y[k:] - size, 0, 1)
            x = intervals.deficit(y, c["s"], c["expected"], cal)
            if x["value"] is None:
                continue
            real = intervals.summary(y, c["s"], c["y"])[0]  # what was removed after clipping at zero
            est.append(x["value"])
            true.append(real)
            claim.append(x["lower"] > 0)
            cover.append(x["lower"] <= real <= x["upper"])
            g.append(c["group"])
        e = np.array(est) - np.array(true)
        out[str(size)] = {"n": len(e), "mean_injected": round(float(np.mean(true)), 4),
                          "mae": round(float(np.abs(e).mean()), 4), "rmse": round(float((e**2).mean() ** 0.5), 4),
                          "bias": round(float(e.mean()), 4), "detected": share(claim, np.array(g)),
                          "interval_contains_truth": round(float(np.mean(cover)), 4)}
    return out
