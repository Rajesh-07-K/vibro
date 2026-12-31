"""Train, compare and register the crop classifiers, with MLflow tracking in a local SQLite file."""
from __future__ import annotations

import hashlib
import json
import platform
from pathlib import Path

import pandas as pd
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from ..config import ROOT
from ..models import ModelVersion
from ..pipeline import config as pcfg
from . import config, crop, extract, features, stages
from .service import MODEL

TRACKING = f"sqlite:///{(ROOT / 'mlflow.db').as_posix()}"


def _table(name: str) -> pd.DataFrame:
    """Cached until the settings, the satellite processing or the feature code change."""
    code = b"".join(Path(m.__file__).read_bytes() for m in (features, stages))
    key = config.config_id("labels", "features", "stages") + pcfg.satellite_config_id()
    key += hashlib.sha256(code).hexdigest()
    path = config.OUT / "labels" / f"{name}_{hashlib.sha256(key.encode()).hexdigest()[:12]}_features.parquet"
    if not path.exists():
        features.table(*extract.load_set(name)).to_parquet(path, index=False)
    return pd.read_parquet(path)


def feature_table() -> tuple[pd.DataFrame, str]:
    parts = [_table(n) for n in config.load()["labels"]["sets"]]
    df = pd.concat(parts, ignore_index=True)
    for name, drop in config.load()["crop_model"]["exclude"].items():
        df = df[~((df.set == name) & df.label.isin(drop))]
    df = df.sort_values(["uid", "cutoff"], ignore_index=True)
    sha = hashlib.sha256(df.round(6).to_csv(index=False).encode()).hexdigest()
    df.to_parquet(config.OUT / f"features_{sha[:12]}.parquet", index=False)
    return df, sha


def headline(res: dict) -> float:
    """Selection score: mean macro F1, without abstention, over unseen countries that have both classes."""
    by = [v for v in res["unseen_country"]["by_country"].values() if v["auc"] is not None]
    return sum(v["forced"]["macro_f1"] for v in by) / len(by)


def run(s: Session) -> dict:
    import mlflow

    df, sha = feature_table()
    mlflow.set_tracking_uri(TRACKING)
    if mlflow.get_experiment_by_name("vibro-paddy") is None:
        mlflow.create_experiment("vibro-paddy", artifact_location=(ROOT / "mlruns").as_uri())
    mlflow.set_experiment("vibro-paddy")
    cid, c = config.config_id("labels", "features", "crop_model"), config.load()["crop_model"]
    results, rows = {}, {}
    for kind in ("random_forest", "xgboost"):
        for weather in (False, True):
            name = f"{kind}{'_with_rain' if weather else ''}"
            res, pred = crop.evaluate(df, kind, weather)
            cols = crop.columns(df, weather)
            model, limits = crop.fit_with_limits(kind, df, cols, c["seed"], c["target_precision"])
            v = (s.scalar(select(func.max(ModelVersion.version)).where(ModelVersion.name == MODEL)) or 0) + 1
            folder = config.OUT / "models" / f"{MODEL}_v{v}"
            file = crop.save(model, kind, folder)
            imp = pd.Series(model.feature_importances_, cols).sort_values(ascending=False).head(12).round(4).to_dict()
            meta = {"kind": kind, "columns": cols, "limits": limits, "weather": weather,
                    "cutoffs": config.load()["features"]["cutoff_days"], "top_features": imp,
                    "training": {"fields": int(df.uid.nunique()), "by_set": df.drop_duplicates("uid").groupby(
                        ["set", "label"]).size().unstack(fill_value=0).to_dict("index")}}
            (folder / "meta.json").write_text(json.dumps(meta, indent=1), encoding="utf-8")
            (folder / "evaluation.json").write_text(json.dumps(res, indent=1), encoding="utf-8")
            pred.to_parquet(folder / "held_out_predictions.parquet", index=False)
            with mlflow.start_run(run_name=name) as r:
                mlflow.log_params({"kind": kind, "weather": weather, "limits": limits, "features": len(cols),
                                   "dataset_sha256": sha, "config_id": cid, "python": platform.python_version(),
                                   "satellite_config": pcfg.satellite_config_id(), "seed": c["seed"]})
                for proto, x in res.items():
                    for cut in map(str, config.load()["features"]["cutoff_days"]):
                        for g in ("forced", "decided"):
                            if x[cut][g]:
                                mlflow.log_metrics({f"{proto}.{cut}d.{g}.{k}": float(q) for k, q in x[cut][g].items()})
                        mlflow.log_metric(f"{proto}.{cut}d.coverage", x[cut]["coverage"])
                mlflow.log_metric("selection_score", headline(res))
                mlflow.log_artifacts(str(folder))
            row = ModelVersion(name=MODEL, version=v, path=folder.relative_to(ROOT).as_posix(), metrics=res,
                               sha256=hashlib.sha256(file.read_bytes()).hexdigest(), dataset_sha256=sha, config_id=cid,
                               mlflow_run_id=r.info.run_id, details=json.loads(json.dumps(meta)) | {"run_name": name})
            s.add(row)
            s.flush()
            results[name], rows[name] = res, row
    best = max(results, key=lambda k: headline(results[k]))
    s.execute(update(ModelVersion).where(ModelVersion.name == MODEL).values(selected=False))
    s.execute(update(ModelVersion).where(ModelVersion.id == rows[best].id).values(selected=True))
    return {"selected": best, "scores": {k: round(headline(v), 3) for k, v in results.items()}, "results": results,
            "dataset_sha256": sha}
