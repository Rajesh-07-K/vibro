"""Load pilot regions and flood events from configs, or record a region decision.

    python scripts/pilot_regions.py load
    python scripts/pilot_regions.py confirm TN-TVR-KOMAL --by "Project lead"
    python scripts/pilot_regions.py list
"""
import argparse
import json
import sys

from _bootstrap import ROOT
from sqlalchemy import select
from sqlalchemy.orm import Session
from vibro import groundtruth as gt
from vibro import registry as reg
from vibro.db import get_engine
from vibro.models import PilotRegion

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
sub = ap.add_subparsers(dest="cmd", required=True)
sub.add_parser("load")
sub.add_parser("list")
for name in ("confirm", "reject"):
    p = sub.add_parser(name)
    p.add_argument("code")
    p.add_argument("--by", required=True)
a = ap.parse_args()

try:
    with Session(get_engine()) as s, s.begin():
        if a.cmd == "load":
            fc = json.loads((ROOT / "data/metadata/pilot_regions.geojson").read_text(encoding="utf-8"))
            for f in fc["features"]:
                reg.load_region(s, f)
            for e in json.loads((ROOT / "configs/flood_events.json").read_text(encoding="utf-8"))["events"]:
                gt.load_event(s, e)
        elif a.cmd != "list":
            reg.decide_region(s, a.code, {"confirm": "confirmed", "reject": "rejected"}[a.cmd], a.by)
        for r in s.scalars(select(PilotRegion).order_by(PilotRegion.code)):
            print(f"{r.code:22} {r.status.value:12} {r.name}, {r.subdistrict}, {r.district}  {r.area_ha} ha")
except reg.RegistryError as e:
    sys.exit(f"error: {e}")
