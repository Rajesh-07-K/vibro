"""Paddy / non-paddy / insufficient evidence. Trained on field surveys outside the Cauvery Delta."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import precision_recall_fscore_support, roc_auc_score
from sklearn.model_selection import GroupKFold

from . import config
from .features import QUALITY, WEATHER, evidence

META = ["uid", "set", "country", "block", "label", "crop", "cutoff"]
CLASSES = ("paddy", "non_paddy", "insufficient_evidence")
JOBS = 8


def columns(df: pd.DataFrame, weather: bool) -> list[str]:
    """Observation counts are left out: they describe the survey region, not the crop."""
    return [c for c in df if c not in (*META, *QUALITY) and (weather or c not in WEATHER)]


def make(kind: str, seed: int):
    if kind == "random_forest":
        return RandomForestClassifier(n_estimators=200, min_samples_leaf=3, max_features="sqrt",
                                      class_weight="balanced_subsample", n_jobs=JOBS, random_state=seed)
    from xgboost import XGBClassifier

    return XGBClassifier(n_estimators=300, max_depth=4, learning_rate=0.05, subsample=0.8, colsample_bytree=0.6,
                         min_child_weight=3, reg_lambda=2.0, n_jobs=JOBS, random_state=seed, eval_metric="logloss")


def fit(kind, df, cols, seed):
    y = (df.label == "paddy").to_numpy(int)
    m = make(kind, seed)
    if kind == "xgboost":
        m.set_params(scale_pos_weight=(y == 0).sum() / max(1, y.sum()))
    # Each field appears once per cut-off; weight it as one field.
    w = 1 / df.groupby("uid").uid.transform("size").to_numpy(float)
    return m.fit(df[cols].to_numpy(float), y, sample_weight=w / w.mean())


def prob(m, df, cols) -> np.ndarray:
    return m.predict_proba(df[cols].to_numpy(float))[:, 1]


def pick_limits(p: np.ndarray, y: np.ndarray, target: float) -> dict[str, float]:
    """Least strict probability limits at which each decision, on its own, reaches the target share of correct calls."""
    grid = np.arange(0.5, 0.96, 0.01)
    hi = next((t for t in grid if (p >= t).sum() >= 20 and y[p >= t].mean() >= target), 0.95)
    lo = next((1 - t for t in grid if (p <= 1 - t).sum() >= 20 and 1 - y[p <= 1 - t].mean() >= target), 0.05)
    return {"paddy": round(float(hi), 2), "non_paddy": round(float(lo), 2)}


def fit_with_limits(kind, df, cols, seed, target):
    """Limits come from predictions for countries left out of the fit. The delta is such an unseen place, and limits
    set within familiar regions proved far too confident there."""
    p = np.full(len(df), np.nan)
    country = df.country.to_numpy()
    for c in np.unique(country):
        out = country == c
        p[out] = prob(fit(kind, df[~out], cols, seed), df[out], cols)
    limits = pick_limits(p, (df.label == "paddy").to_numpy(int), target)
    return fit(kind, df, cols, seed), limits


def decide(p: float, limits: dict[str, float], reasons: list[str]) -> str:
    if reasons or limits["non_paddy"] < p < limits["paddy"]:
        return "insufficient_evidence"
    return "paddy" if p >= limits["paddy"] else "non_paddy"


def splits(df: pd.DataFrame):
    """(protocol, fold, train index, test index). No field, nor its 0.1 degree block, is on both sides."""
    for i, (a, b) in enumerate(GroupKFold(5).split(df, groups=df.block)):
        yield "unseen_block", str(i), a, b
    for c in sorted(df.country.unique()):
        t = (df.country == c).to_numpy()
        yield "unseen_country", c, np.flatnonzero(~t), np.flatnonzero(t)
    for s in sorted(df.set.unique()):
        same = df[df.set == s]
        if df[df.country == same.country.iloc[0]].set.nunique() < 2:
            continue
        for i, (_, b) in enumerate(GroupKFold(2).split(same, groups=same.block)):
            blocks = set(same.iloc[b].block)
            test = ((df.set == s) & df.block.isin(blocks)).to_numpy()
            train = ((df.set != s) & ~df.block.isin(blocks)).to_numpy()
            yield "unseen_season_and_block", f"{s}/{i}", np.flatnonzero(train), np.flatnonzero(test)


def score(d: pd.DataFrame) -> dict:
    y = d.label.to_numpy()
    out = {"fields": int(d.uid.nunique()), "paddy": int((y == "paddy").sum()),
           "auc": round(float(roc_auc_score(y == "paddy", d.p)), 3) if len(set(y)) == 2 else None}
    forced = np.where(d.p >= 0.5, "paddy", "non_paddy")
    done = d[d.decision != "insufficient_evidence"]
    for name, yy, pp in (("forced", y, forced), ("decided", done.label, done.decision)):
        if len(yy) == 0:
            out[name] = None
            continue
        pr, rc, f1, _ = precision_recall_fscore_support(yy, pp, labels=["paddy", "non_paddy"], zero_division=0)
        out[name] = {"precision": round(pr[0], 3), "recall": round(rc[0], 3), "f1": round(f1[0], 3),
                     "macro_f1": round(f1.mean(), 3)}
    out["coverage"] = round(len(done) / len(d), 3)
    out["confusion"] = {a: {b: int(((y == a) & (d.decision == b)).sum()) for b in CLASSES} for a in CLASSES[:2]}
    return out


def evaluate(df: pd.DataFrame, kind: str, weather: bool) -> tuple[dict, pd.DataFrame]:
    c, cols, parts = config.load()["crop_model"], columns(df, weather), []
    gate = [evidence(r) for r in df[list(QUALITY)].to_dict("records")]
    for proto, fold, a, b in splits(df):
        m, t = fit_with_limits(kind, df.iloc[a], cols, c["seed"], c["target_precision"])
        d = df.iloc[b][META].assign(protocol=proto, fold=fold, limit_paddy=t["paddy"], limit_non_paddy=t["non_paddy"],
                                      p=prob(m, df.iloc[b], cols))
        d["decision"] = [decide(p, t, gate[i]) for p, i in zip(d.p, b, strict=True)]
        parts.append(d)
    pred = pd.concat(parts, ignore_index=True)
    res = {}
    for proto, d in pred.groupby("protocol"):
        res[proto] = {str(k): score(x) for k, x in d.groupby("cutoff")}
        full = d[d.cutoff == d.cutoff.max()]
        key = "country" if proto == "unseen_country" else "set"
        res[proto]["by_" + key] = {k: score(x) for k, x in full.groupby(key)}
    return res, pred


def save(model, kind: str, path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    if kind == "xgboost":
        out = path / "model.ubj"
        model.save_model(out)
    else:
        import skops.io as sio

        out = path / "model.skops"
        sio.dump(model, out)
    return out


def load(path: Path, sha256: str | None = None) -> tuple[object, dict]:
    """The file must match the hash recorded at training time: tree arrays are used without bounds checks."""
    meta = json.loads((path / "meta.json").read_text(encoding="utf-8"))
    file = path / ("model.ubj" if meta["kind"] == "xgboost" else "model.skops")
    if sha256 and hashlib.sha256(file.read_bytes()).hexdigest() != sha256:
        raise ValueError(f"{file} does not match its registered hash")
    if meta["kind"] == "xgboost":
        from xgboost import XGBClassifier

        m = XGBClassifier()
        m.load_model(file)
    else:
        import skops.io as sio

        m = sio.load(file, trusted=["sklearn.tree._tree.Tree"])
    return m, meta


def predict(model, meta: dict, f: dict) -> dict:
    reasons = evidence(f)
    p = float(model.predict_proba(np.array([[f.get(c, np.nan) for c in meta["columns"]]], float))[0, 1])
    lo, hi = min(meta["cutoffs"]), max(meta["cutoffs"])
    if f["days_elapsed"] < lo:
        reasons.append(f"only_{int(f['days_elapsed'])}_days_observed_model_needs_{lo}")
    return {"class": decide(p, meta["limits"], reasons), "paddy_probability": round(p, 3),
            "limits": meta["limits"], "reasons": reasons or (
                [] if decide(p, meta["limits"], []) != "insufficient_evidence" else ["model_not_confident"]),
            "note": "model never validated in the Cauvery Delta", "window_days": [lo, hi]}
