"""Verify the Phase 1 environment. Prints no credentials. Exit code 1 if a required check fails.

    python scripts/check_environment.py [--skip-ee]
"""
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from importlib.metadata import PackageNotFoundError, version

from _bootstrap import ROOT

PACKAGES = ["fastapi", "sqlalchemy", "alembic", "psycopg", "geoalchemy2", "geopandas", "shapely", "pyproj",
            "pandas", "earthengine-api", "mlflow", "pytest", "openpyxl", "pillow"]


def packages():
    missing = []
    for p in PACKAGES:
        try:
            version(p)
        except PackageNotFoundError:
            missing.append(p)
    return not missing, f"missing: {missing}" if missing else f"{len(PACKAGES)} packages present"


def tools():
    out = []
    for t in ("git", "node", "npm"):
        exe = shutil.which(t)
        if not exe:
            return False, f"{t} not found"
        out.append(f"{t} {subprocess.run([exe, '--version'], capture_output=True, text=True).stdout.split()[-1]}")
    return True, ", ".join(out)


def database():
    from sqlalchemy import text
    from vibro.db import database_status, get_engine

    st = database_status(get_engine())
    with get_engine().connect() as c:
        rev = c.scalar(text("select version_num from alembic_version"))
        n = c.scalar(text("select count(*) from registry.pilot_regions where status = 'confirmed'"))
    ok = st["postgis"] != "NOT INSTALLED" and rev is not None
    return ok, f"{st['database']}, PostgreSQL {st['postgresql']}, PostGIS {st['postgis']}, migration {rev}, " \
               f"{n} confirmed regions"


def evidence_store():
    from vibro.config import get_settings

    d = get_settings().evidence_dir
    return bool(d and d.is_dir()), "configured outside the repository" if d and d.is_dir() else "folder not set up"


def earth_engine():
    import ee
    from vibro.config import get_settings

    project = get_settings().ee_project
    ee.Initialize(project=project)
    ee.data.setDeadline(30_000)
    return ee.Number(41).add(1).getInfo() == 42, f"project {project} answered a compute request"


checks = {"python packages": packages, "tools": tools, "database": database, "evidence store": evidence_store}
if "--skip-ee" not in sys.argv:
    checks["earth engine"] = earth_engine


def run(fn):
    try:
        return fn()
    except Exception as e:  # report every failure, never the connection string
        return False, f"{type(e).__name__}: check .env and docs/installation.md"


with ThreadPoolExecutor() as ex:
    results = dict(zip(checks, ex.map(run, checks.values()), strict=True))
print(f"python {sys.version.split()[0]}  root {ROOT}")
for name, (ok, msg) in results.items():
    print(f"[{'PASS' if ok else 'FAIL'}] {name}: {msg}")
sys.exit(0 if all(ok for ok, _ in results.values()) else 1)
