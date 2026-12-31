"""Counterfactual growth and experimental deficit attribution (Phase 4).

    python scripts/counterfactual.py panel                    comparison squares: satellite and weather, 8 seasons
    python scripts/counterfactual.py build                    tune, test (placebo, synthetic) and register the engine
    python scripts/counterfactual.py run --area TEST-CTB-01 --event NGP-2025-11
    python scripts/counterfactual.py experiments              results of the selected engine
    python scripts/counterfactual.py simulation               what still blocks the crop simulation
    python scripts/counterfactual.py status

Run scripts/intelligence.py exposure for the same area and event first. Use --field CODE for a genuine field.
"""
import argparse
import json
import sys

from _bootstrap import ROOT  # noqa: F401
from sqlalchemy import select
from sqlalchemy.orm import Session
from vibro.counterfactual import config, panel, service, simulation
from vibro.db import get_engine
from vibro.intelligence.service import event_by_code
from vibro.models import Area, CounterfactualPoint, CounterfactualRun, Experiment, FloodEvent, ModelVersion
from vibro.pipeline import runner, satellite
from vibro.registry import RegistryError

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
sub = ap.add_subparsers(dest="cmd", required=True)
for name in ("panel", "build", "experiments", "simulation", "status"):
    sub.add_parser(name)
p = sub.add_parser("run")
g = p.add_mutually_exclusive_group(required=True)
g.add_argument("--area")
g.add_argument("--field")
p.add_argument("--event", required=True)
a = ap.parse_args()


def cmd_run(s: Session) -> None:
    area = runner.resolve_area(s, area=a.area, field=a.field, region=None)
    r = service.run(s, area, event_by_code(s, a.event))
    d = r.content["decision"]
    print(f"{area.code} {a.event} v{r.version}: {d['answer']}  [{r.method}]")
    for x in d["reasons"]:
        print("  reason:", x)
    print("  exposure:", json.dumps(r.content["exposure"]))
    print("  experimental working:", json.dumps(r.content["deficits"]))
    print("  controls:", r.content["matched_fields"]["controls"], json.dumps(r.content["excluded_controls"]))
    print("  past seasons:", json.dumps(r.content["historical"]), " backtest", r.content["backtest_rmse"])
    print("  period     observed (error)  expected   90% interval     reference")
    q = select(CounterfactualPoint).where(CounterfactualPoint.run_id == r.id).order_by(CounterfactualPoint.period)
    f = lambda v: "  -  " if v is None else f"{v:5.2f}"  # noqa: E731
    for x in s.scalars(q):
        print(f"  {x.starts_on} {f(x.observed)} ({f(x.observed_error)})    {f(x.expected)}   {f(x.lower)} -{f(x.upper)}"
              f"   {f(x.reference)}")
    print(" ", d["note"], d["recommendation"] or "")


def main() -> int:
    if a.cmd == "simulation":
        print(json.dumps(simulation.status(), indent=1))
        return 0
    if a.cmd == "panel":
        satellite.init()
        for sy in config.load()["panel"]["season_years"]:
            print(sy, panel.extract_season(sy), flush=True)
        return 0
    with Session(get_engine(), expire_on_commit=False) as s:
        if a.cmd == "build":
            print(json.dumps(service.build(s, lambda m: print(m, flush=True)), indent=1))
        elif a.cmd == "run":
            cmd_run(s)
        elif a.cmd == "experiments":
            m, _ = service.selected(s)
            for x in s.scalars(select(Experiment).where(Experiment.model_version_id == m.id)):
                print(f"\n{x.name}{' (SYNTHETIC)' if x.is_synthetic else ''}: {x.description}")
                print(json.dumps(x.metrics, indent=1))
        else:
            for m in s.scalars(select(ModelVersion).where(ModelVersion.name == service.NAME)):
                print(f"engine v{m.version} {m.details['run_name']} placebo passed: {m.metrics['placebo_passed']}"
                      f"{'  <- selected' if m.selected else ''}")
            c = CounterfactualRun
            q = select(Area.code, FloodEvent.code, c.version, c.verdict, c.reasons).join(Area, Area.id == c.area_id)
            for r in s.execute(q.join(FloodEvent, FloodEvent.id == c.event_id).order_by(Area.code, c.created_at)):
                print(f"  {r[0]:14}{r[1]:18}v{r[2]} {r[3]} {', '.join(r[4])}")
        s.commit()
    return 0


try:
    sys.exit(main())
except (RegistryError, ValueError, OSError) as e:
    sys.exit(f"error: {e}")
