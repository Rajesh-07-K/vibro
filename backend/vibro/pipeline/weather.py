"""Daily weather. ERA5-Land and NASA POWER are coarse models; neither measures a field."""
from __future__ import annotations

import csv
import math
from datetime import date, datetime, timedelta
from pathlib import Path

from shapely.geometry.base import BaseGeometry

from . import config
from .retry import with_retry
from .satellite import to_ee

FIELDS = ("rainfall_mm", "temp_mean_c", "temp_min_c", "temp_max_c", "solar_mj_m2", "wind_speed_10m_ms",
          "soil_water_m3m3", "soil_wetness_index")


def _finish(row: dict, required: tuple[str, ...]) -> dict:
    missing = [k for k in required if row.get(k) is None]
    row["quality_flags"] = [f"missing:{k}" for k in missing]
    if (r := row.get("rainfall_mm")) is not None and not 0 <= r <= 1000:
        row["quality_flags"].append("implausible_rainfall")
    return row


def era5_land(geom: BaseGeometry, start: date, end: date) -> list[dict]:
    import ee

    name = config.load()["era5_land"]["collection"]
    pt = geom.representative_point()
    bands = {
        "temperature_2m": "t", "temperature_2m_min": "tmin", "temperature_2m_max": "tmax",
        "total_precipitation_sum": "rain", "surface_solar_radiation_downwards_sum": "solar",
        "u_component_of_wind_10m": "u", "v_component_of_wind_10m": "v", "volumetric_soil_water_layer_1": "sw",
    }
    col = ee.ImageCollection(name).filterDate(str(start), str(end + timedelta(days=1))).select(
        list(bands), list(bands.values()))
    proj, g = col.first().projection(), to_ee(pt)

    def f(img):
        st = img.reduceRegion(reducer=ee.Reducer.first(), geometry=g, crs=proj)
        return ee.Feature(None, st).set("d", img.date().format("YYYY-MM-dd"))

    rows = []
    for ft in with_retry(ee.FeatureCollection(col.map(f)).getInfo)["features"]:
        p = ft["properties"]

        def k(name, fn, p=p):
            return None if p.get(name) is None else fn(p[name])

        rows.append(_finish({
            "source": "era5_land", "observed_on": date.fromisoformat(p["d"]),
            # Tiny negative accumulations are packing artefacts of the source, not rain.
            "rainfall_mm": k("rain", lambda x: 0.0 if -1e-6 < x < 0 else x * 1000),
            "temp_mean_c": k("t", lambda x: x - 273.15), "temp_min_c": k("tmin", lambda x: x - 273.15),
            "temp_max_c": k("tmax", lambda x: x - 273.15), "solar_mj_m2": k("solar", lambda x: x / 1e6),
            "wind_speed_10m_ms": None if p.get("u") is None or p.get("v") is None else math.hypot(p["u"], p["v"]),
            "soil_water_m3m3": k("sw", float),
            "details": {"dataset": name, "grid_deg": 0.1, "day": "UTC", "soil_layer": "0-7 cm",
                        "wind": "speed of the daily mean vector; lower than the mean speed"},
        }, FIELDS[:7]))
    return rows


def nasa_power(geom: BaseGeometry, start: date, end: date) -> list[dict]:
    import requests

    cfg = config.load()["nasa_power"]
    step = cfg["coordinate_step_deg"]
    pt = geom.representative_point()
    # Rounded: the grid is far coarser, and exact field locations need not leave this system.
    lon, lat = (round(round(c / step) * step, 4) for c in (pt.x, pt.y))
    names = {"PRECTOTCORR": "rainfall_mm", "T2M": "temp_mean_c", "T2M_MIN": "temp_min_c", "T2M_MAX": "temp_max_c",
             "ALLSKY_SFC_SW_DWN": "solar_mj_m2", "WS10M": "wind_speed_10m_ms", "GWETTOP": "soil_wetness_index"}

    def get() -> dict:
        r = requests.get(cfg["url"], timeout=60, params={
            "parameters": ",".join(names), "community": "AG", "longitude": lon, "latitude": lat,
            "start": f"{start:%Y%m%d}", "end": f"{end:%Y%m%d}", "format": "JSON", "time-standard": "UTC"})
        r.raise_for_status()
        return r.json()

    d = with_retry(get)
    units = {k: v["units"] for k, v in d["parameters"].items()}
    if units["PRECTOTCORR"] != "mm/day" or units["ALLSKY_SFC_SW_DWN"] != "MJ/m^2/day":
        raise RuntimeError(f"NASA POWER changed its units: {units}")
    fill, par, rows = d["header"]["fill_value"], d["properties"]["parameter"], []
    for day in sorted(par["T2M"]):
        vals = {names[k]: None if par[k].get(day, fill) == fill else par[k][day] for k in names}
        rows.append(_finish({
            "source": "nasa_power", "observed_on": datetime.strptime(day, "%Y%m%d").date(), **vals,
            "details": {"dataset": "NASA POWER daily", "api_version": d["header"]["api"]["version"], "day": "UTC",
                        "inputs": d["header"]["sources"], "requested_lon_lat": [lon, lat]},
        }, tuple(names.values())))
    return rows


def imd_csv(path: Path, mapping: dict) -> list[dict]:
    """Station or gridded rainfall exported by IMD as CSV. See configs/imd_import.example.json."""
    rows, seen = [], set()
    missing = {str(m) for m in mapping.get("missing_values", ["", "-999", "-99.9", "NA"])}
    with open(path, newline="", encoding=mapping.get("encoding", "utf-8-sig")) as fh:
        reader = csv.DictReader(fh)
        need = {mapping["date_column"], *mapping["columns"].values()}
        if need - set(reader.fieldnames or []):
            raise ValueError(f"columns not in file: {sorted(need - set(reader.fieldnames or []))}")
        if bad := set(mapping["columns"]) - set(FIELDS):
            raise ValueError(f"unknown target fields: {sorted(bad)}")
        for n, r in enumerate(reader, start=2):
            try:
                day = datetime.strptime(r[mapping["date_column"]].strip(), mapping["date_format"]).date()
                vals = {k: None if r[c].strip() in missing else float(r[c]) for k, c in mapping["columns"].items()}
            except ValueError as e:
                raise ValueError(f"row {n}: {e}") from e
            if day in seen:
                raise ValueError(f"row {n}: duplicate date {day}")
            seen.add(day)
            rows.append(_finish({"source": "imd", "observed_on": day, **vals, "details": {
                "dataset": "IMD", "station": mapping["station"], "day": mapping.get("day", "24 h to 08:30 IST"),
                "file": path.name}}, tuple(mapping["columns"])))
    return rows
