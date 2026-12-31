"""Import fields or ground-truth observations. Dry run unless --commit is given.

    python scripts/import_data.py fields FILE.geojson --source "Komal survey Jan 2027"
    python scripts/import_data.py observations FILE.xlsx --source "Komal survey Jan 2027" --commit
"""
import argparse
import sys
from pathlib import Path

from _bootstrap import ROOT  # noqa: F401
from pydantic import ValidationError
from sqlalchemy.orm import Session
from vibro import groundtruth as gt
from vibro import registry as reg
from vibro.db import get_engine
from vibro.schemas import DataSourceIn

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
ap.add_argument("kind", choices=["fields", "observations"])
ap.add_argument("file", type=Path)
ap.add_argument("--source", required=True, help="provenance name, e.g. survey campaign")
ap.add_argument("--source-type", default="field_survey",
                choices=["field_survey", "government_record", "insurance_record"])
ap.add_argument("--commit", action="store_true")
a = ap.parse_args()
if not a.file.is_file():
    sys.exit(f"error: {a.file} not found")
try:
    src = DataSourceIn(name=a.source, source_type=a.source_type)
    with Session(get_engine()) as s, s.begin():
        if a.kind == "fields":
            import geopandas as gpd
            report = reg.import_fields(s, gpd.read_file(a.file), src, not a.commit)
        else:
            report = gt.import_observations(s, gt.read_table(a.file, a.file.name), src, not a.commit)
except (reg.RegistryError, ValidationError) as e:
    sys.exit(f"error: {e}")
for label, rows in (("ERROR", report.errors), ("warning", report.warnings)):
    for r in rows:
        print(f"{label} row {r.row} [{r.identifier or '-'}]: {'; '.join(r.errors)}")
state = "COMMITTED" if report.committed else "dry run, nothing saved" if not report.errors else "nothing saved"
print(f"{report.accepted}/{report.total} rows valid - {state}")
sys.exit(1 if report.errors else 0)
