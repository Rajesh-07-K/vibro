"""Crop fingerprints and flood exposure (Phase 3).

    python scripts/intelligence.py labels                     download and summarise the licensed field surveys
    python scripts/intelligence.py extract [SET ...]          satellite and rain series for the labelled fields
    python scripts/intelligence.py train                      train, compare and register the crop classifiers
    python scripts/intelligence.py fingerprint --area CODE --season samba --season-year 2025-26 --as-of 2026-01-15
    python scripts/intelligence.py fingerprint --area CODE --event NGP-2025-11      frozen before the event
    python scripts/intelligence.py exposure --area TEST-TVM-01 --event NGP-2025-11
    python scripts/intelligence.py map --region TN-NGP-THIRUVAIMUR --event NGP-2025-11
    python scripts/intelligence.py status

Use --field CODE for a genuine field. Run scripts/pipeline.py for the same area and season first.
"""
import argparse
import json
import sys
from datetime import date

from _bootstrap import ROOT
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from vibro.db import get_engine
from vibro.intelligence import config, extract, flood, labels, service, train
from vibro.models import Area, Fingerprint, FloodEvent, FloodExposure, ModelVersion
from vibro.pipeline import runner, satellite
from vibro.registry import RegistryError

SETS = list(config.load()["labels"]["sets"])
ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
sub = ap.add_subparsers(dest="cmd", required=True)
target = argparse.ArgumentParser(add_help=False)
g = target.add_mutually_exclusive_group(required=True)
for k in ("--area", "--field", "--region"):
    g.add_argument(k)
for k in ("labels", "train", "status"):
    sub.add_parser(k)
sub.add_parser("extract").add_argument("sets", nargs="*", choices=[[], *SETS], default=[])
p = sub.add_parser("fingerprint", parents=[target])
p.add_argument("--season", choices=list(config.load()["features"]["season_start"]))
p.add_argument("--season-year")
p.add_argument("--as-of", type=date.fromisoformat)
p.add_argument("--event")
p = sub.add_parser("exposure", parents=[target])
p.add_argument("--event", required=True)
p = sub.add_parser("map", parents=[target])
p.add_argument("--event", required=True)
a = ap.parse_args() if __name__ == "__main__" else None  # worker processes import this file


def area_of(s: Session) -> Area:
    return runner.resolve_area(s, area=a.area, field=a.field, region=a.region)


def cmd_labels() -> None:
    sha, out = labels.fetch(), {}
    for n in SETS:
        _, out[n] = labels.load_set(n)
        print(n, json.dumps(out[n]["available"]), "used", json.dumps(out[n]["used"]), "blocks", out[n]["blocks"])
    path = ROOT / "data/metadata/label_sources.json"
    path.write_text(json.dumps({"config_id": config.config_id("labels"), "sha256": sha, "sets": out}, indent=1) + "\n",
                    encoding="utf-8")


def cmd_train(s: Session) -> None:
    r = train.run(s)
    for name, res in r["results"].items():
        print(f"\n{name}  selection score {r['scores'][name]}")
        for proto, x in res.items():
            d = x["165"]
            print(f"  {proto:24} n={d['fields']:5} auc={d['auc']}  forced {d['forced']}\n{'':27}decided {d['decided']}"
                  f"  coverage {d['coverage']}")
    print("\nselected:", r["selected"])


def cmd_fingerprint(s: Session) -> None:
    area = area_of(s)
    if a.event:
        e = service.event_by_code(s, a.event)
        f = service.store_fingerprint(s, area, *service.season_of(e.period_start), e.period_start, e)
    elif a.season and a.season_year and a.as_of:
        f = service.store_fingerprint(s, area, a.season, a.season_year, a.as_of)
    else:
        raise ValueError("give either --event, or --season, --season-year and --as-of")
    c = f.content
    print(f"{area.code} ({area.kind.value}) {f.season} {f.season_year} as of {f.as_of} v{f.version}"
          f"{' frozen' if f.frozen_for_event_id else ''}  {f.id}")
    for k in ("crop", "planting", "growth_stage", "quality"):
        print(f"  {k}: {json.dumps(c[k])}")
    print(f"  condition: {f.condition} ({c['pre_event_condition']['alignment']})")


def cmd_exposure(s: Session) -> None:
    area, e = area_of(s), service.event_by_code(s, a.event)
    if area.kind.value == "region":
        raise ValueError("a village average means nothing for one field; use `map` for a region")
    satellite.init()
    geom = service.geometry(area)
    cls, _ = flood.exposure_image(geom, e.period_start, e.period_end)
    x = service.assess_exposure(s, area, e, flood.context(geom), flood.map_stats(cls, geom) if cls else None)
    v = x.evidence
    print(f"{area.code} {e.code} v{x.version}: {x.status} (confidence {x.confidence})")
    print(f"  duration {v['duration']}\n  depth {v['depth']}\n  passes {v['states']}  rain {v['rain']['heavy']} "
          f"{json.dumps(v['rain']['sources'])}\n  why {v['reasons']}\n  pixels {json.dumps(v['pixels'])}")


def cmd_map(s: Session) -> None:
    area, e = area_of(s), service.event_by_code(s, a.event)
    satellite.init()
    geom = service.geometry(area)
    cls, meta = flood.exposure_image(geom, e.period_start, e.period_end)
    if cls is None:
        raise ValueError("no orbit has enough baseline scenes and an event scene")
    stats = flood.map_stats(cls, geom)
    d = service.store_map(s, area, e, flood.download_map(cls, geom), stats, meta)
    print(f"{d.name} v{d.version}  {d.path}\n{json.dumps(meta)}\n{json.dumps(stats, indent=1)}")


def cmd_status(s: Session) -> None:
    for m in s.scalars(select(ModelVersion).order_by(ModelVersion.version)):
        print(f"{m.name} v{m.version} {m.details['run_name']:28} limits {m.details['limits']}"
              f"{'  <- selected' if m.selected else ''}")
    print("fingerprints:", s.scalar(select(func.count()).select_from(Fingerprint)))
    q = select(Area.code, FloodEvent.code, FloodExposure.version, FloodExposure.status, FloodExposure.confidence).join(
        Area, Area.id == FloodExposure.area_id).join(FloodEvent, FloodEvent.id == FloodExposure.event_id)
    for r in s.execute(q.order_by(Area.code, FloodEvent.period_start, FloodExposure.version)):
        print(f"  {r[0]:14}{r[1]:18}v{r[2]} {r[3]} ({r[4]})")


def main() -> int:
    if a.cmd == "labels":
        cmd_labels()
        return 0
    if a.cmd == "extract":
        satellite.init()
        for n in a.sets or SETS:
            print(n, extract.extract_set(n, labels.load_set(n)[0]), flush=True)
        return 0
    with Session(get_engine(), expire_on_commit=False) as s:
        {"train": cmd_train, "fingerprint": cmd_fingerprint, "exposure": cmd_exposure, "map": cmd_map,
         "status": cmd_status}[a.cmd](s)
        s.commit()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (RegistryError, ValueError, OSError) as e:
        sys.exit(f"error: {e}")
