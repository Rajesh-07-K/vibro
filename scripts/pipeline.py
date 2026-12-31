"""Satellite and weather pipeline.

    python scripts/pipeline.py load-test-areas
    python scripts/pipeline.py run --area TEST-KVK-01 --season samba --season-year 2025-26
    python scripts/pipeline.py run --region TN-NGP-THIRUVAIMUR --start 2025-10-01 --end 2025-11-30
    python scripts/pipeline.py run --field FIELD-CODE --season samba --season-year 2025-26
    python scripts/pipeline.py raster --area TEST-KVK-01 --scene SCENE_ID
    python scripts/pipeline.py import-imd --area TEST-KVK-01 --file rain.csv --mapping configs/my_station.json
    python scripts/pipeline.py availability [EVENT-CODE]
    python scripts/pipeline.py status

A run only fetches what is not stored yet, so repeating it is safe.
"""
import argparse
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from _bootstrap import ROOT
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from vibro.db import get_engine
from vibro.models import Area, DatasetVersion, FloodEvent, PilotRegion, PipelineRun, SatelliteObservation
from vibro.pipeline import config, dataset, runner, satellite, weather
from vibro.registry import RegistryError

TEST_AREAS = ROOT / "data/metadata/test_areas.geojson"
AVAILABILITY = ROOT / "data/metadata/event_availability.json"

ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
sub = ap.add_subparsers(dest="cmd", required=True)
target = argparse.ArgumentParser(add_help=False)
g = target.add_mutually_exclusive_group(required=True)
for k in ("--area", "--field", "--region"):
    g.add_argument(k)
sub.add_parser("load-test-areas")
sub.add_parser("status")
p = sub.add_parser("run", parents=[target])
p.add_argument("--season", choices=[k for k in config.load()["season_windows"] if not k.startswith("_")])
p.add_argument("--season-year", help="for example 2025-26")
p.add_argument("--start", type=date.fromisoformat)
p.add_argument("--end", type=date.fromisoformat)
p.add_argument("--sources", nargs="+", choices=runner.SOURCES, default=list(runner.SOURCES))
p = sub.add_parser("raster", parents=[target])
p.add_argument("--scene", required=True)
p = sub.add_parser("import-imd", parents=[target])
p.add_argument("--file", type=Path, required=True)
p.add_argument("--mapping", type=Path, required=True)
p = sub.add_parser("availability")
p.add_argument("event", nargs="?")
a = ap.parse_args()


def area_of(s: Session) -> Area:
    return runner.resolve_area(s, area=a.area, field=a.field, region=a.region)


def cmd_run(s: Session) -> int:
    if a.season and a.season_year and not (a.start or a.end):
        (start, end), label = config.season_window(a.season, a.season_year), f"{a.season}_{a.season_year}"
    elif a.start and a.end and not (a.season or a.season_year):
        start, end, label = a.start, a.end, f"{a.start}_{a.end}"
    else:
        raise ValueError("give either --season with --season-year, or --start with --end")
    end = min(end, date.today())
    satellite.init()
    area = area_of(s)
    run = runner.run_area(s, area, start, end, a.sources)
    print(f"run {run.id}  {area.code} ({area.kind.value})  {start} to {end}  {run.status}")
    for k, v in run.results.items():
        print(f"  {k:14}", *(f"{x}={y}" for x, y in v.items()))
    v = dataset.export_season(s, area, start, end, label)
    s.commit()
    print(f"dataset {v.name} v{v.version}  {v.row_count} rows  {v.path}")
    print(json.dumps(v.details, indent=1))
    return 0 if run.status == "completed" else 1


def cmd_availability(s: Session) -> None:
    """Scenes near each event, over the pilot villages. Says nothing about whether a field was exposed."""
    import ee

    satellite.init()
    out = json.loads(AVAILABILITY.read_text(encoding="utf-8")) if AVAILABILITY.exists() else {}
    q = select(FloodEvent).order_by(FloodEvent.period_start)
    events = list(s.scalars(q.where(FloodEvent.code == a.event) if a.event else q))
    if not events:
        raise ValueError(f"event {a.event} not found")
    from geoalchemy2.shape import to_shape

    regions = {r.code: satellite.to_ee(to_shape(r.boundary)) for r in s.scalars(select(PilotRegion))}
    for e in events:
        start, stop = str(e.period_start - timedelta(days=30)), str(e.period_end + timedelta(days=31))

        def dates(col, geom, start=start, stop=stop):
            d = col.filterBounds(geom).filterDate(start, stop).map(
                lambda i: i.set("d", i.date().format("YYYY-MM-dd")))
            return ee.List(d.aggregate_array("d")).distinct().sort()

        clear = satellite.s2_collection().filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 30))
        out[e.code] = {"searched": [start, stop], "checked_on": str(date.today())} | satellite.with_retry(
            ee.Dictionary({c: ee.Dictionary({"sentinel1_grd": dates(satellite.s1_collection(), geom),
                                             "sentinel2_sr": dates(satellite.s2_collection(), geom),
                                             "sentinel2_sr_scene_cloud_under_30pct": dates(clear, geom)})
                           for c, geom in regions.items()}).getInfo)
        print(e.code, {c: {k: len(v) for k, v in x.items()} for c, x in out[e.code].items() if c in regions})
    AVAILABILITY.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")


def cmd_status(s: Session) -> None:
    so = SatelliteObservation
    for area in s.scalars(select(Area).order_by(Area.code)):
        n, ok, first, last = s.execute(select(
            func.count(), func.count().filter(so.usable), func.min(so.acquired_at), func.max(so.acquired_at)
        ).where(so.area_id == area.id)).one()
        span = f"{first:%Y-%m-%d} to {last:%Y-%m-%d}" if n else "-"
        print(f"{area.code:24}{area.kind.value:8}{area.area_ha:9.2f} ha  scenes {n:4} usable {ok:4}  {span}")
    print("runs:", dict(s.execute(select(PipelineRun.status, func.count()).group_by(PipelineRun.status)).all()))
    print("dataset versions:", s.scalar(select(func.count()).select_from(DatasetVersion)))


def main() -> int:
    with Session(get_engine(), expire_on_commit=False) as s:
        if a.cmd == "run":
            return cmd_run(s)
        if a.cmd == "load-test-areas":
            for f in json.loads(TEST_AREAS.read_text(encoding="utf-8"))["features"]:
                q = f["properties"]
                area = runner.add_test_area(s, q["code"], q["pilot_region_code"], f["geometry"], q["notes"])
                print(area.code, area.kind.value, area.area_ha, "ha")
        elif a.cmd == "raster":
            area = area_of(s)
            obs = s.scalars(select(SatelliteObservation).where(
                SatelliteObservation.area_id == area.id, SatelliteObservation.scene_id == a.scene)).first()
            if obs is None:
                raise ValueError(f"scene {a.scene} is not stored for {area.code}; run the pipeline for its date first")
            satellite.init()
            from geoalchemy2.shape import to_shape

            v = dataset.export_raster(s, area, obs, satellite.download_raster(
                to_shape(area.boundary), obs.source, obs.scene_id))
            print(f"{v.name} v{v.version}  {v.path}")
        elif a.cmd == "import-imd":
            rows = weather.imd_csv(a.file, json.loads(a.mapping.read_text(encoding="utf-8")))
            area = area_of(s)
            run = runner.start_run(s, area, {"source": "imd", "file": a.file.name})
            run.results = {"imd": {"retrieved": len(rows), "stored": runner.store_weather(s, run, rows)}}
            run.status, run.finished_at = "completed", func.now()
            print(run.results)
        elif a.cmd == "availability":
            cmd_availability(s)
        else:
            cmd_status(s)
        s.commit()
    return 0


try:
    sys.exit(main())
except (RegistryError, ValueError, OSError) as e:
    sys.exit(f"error: {e}")
