"""Optional crop simulation with PCSE/WOFOST. Blocked unless validated local paddy parameters are configured.

Nothing here supplies default crop parameters: published values for other varieties and places would look like
evidence about a delta field without being any.
"""
from __future__ import annotations

import importlib.util
import json
from datetime import date

import numpy as np
import pandas as pd

from ..config import ROOT
from . import config, indicator

REQUIRED = ("crop", "soil", "site", "validation")


class Blocked(RuntimeError):
    pass


def status() -> dict:
    """What still stops the simulation; `ready` only when nothing does."""
    c, missing = config.load()["simulation"], []
    if not c["enabled"]:
        missing.append("disabled_in_configuration")
    if not c["parameter_file"] or not (ROOT / c["parameter_file"]).exists():
        missing.append("no_validated_local_paddy_parameters")
    else:
        p = json.loads((ROOT / c["parameter_file"]).read_text(encoding="utf-8"))
        missing += [f"parameter_file_lacks_{k}" for k in REQUIRED if not p.get(k)]
        if not (p.get("validation") or {}).get("local_field_data"):
            missing.append("parameters_not_validated_on_local_fields")
    if not c["validation_reference"]:
        missing.append("no_validation_reference")
    if not c["lai_to_indicator"]:
        missing.append("no_calibrated_leaf_area_to_indicator_relation")
    if importlib.util.find_spec("pcse") is None:
        missing.append("pcse_not_installed")
    return {"status": "blocked" if missing else "ready", "missing": missing, "model": c["model"]}


def weather_provider(w: pd.DataFrame, lat: float, lon: float, elevation: float):
    """Daily station-like records from stored weather. Needs every variable; gaps raise an error in PCSE."""
    from pcse.base import WeatherDataContainer, WeatherDataProvider
    from pcse.util import reference_ET

    class Provider(WeatherDataProvider):
        def __init__(self):
            super().__init__()
            self.latitude, self.longitude, self.elevation = lat, lon, elevation
            for x in w.itertuples():
                e0, es0, et0 = reference_ET(DAY=x.date, LAT=lat, ELEV=elevation, TMIN=x.temp_min_c, TMAX=x.temp_max_c,
                                            IRRAD=x.radiation_mj * 1e6, VAP=x.vapour_hpa, WIND=x.wind_ms,
                                            ANGSTA=0.25, ANGSTB=0.5, ETMODEL="PM")
                self._store_WeatherDataContainer(WeatherDataContainer(
                    LAT=lat, LON=lon, ELEV=elevation, DAY=x.date, IRRAD=x.radiation_mj * 1e6, TMIN=x.temp_min_c,
                    TMAX=x.temp_max_c, VAP=x.vapour_hpa, WIND=x.wind_ms, RAIN=x.rainfall_mm / 10, E0=e0 / 10,
                    ES0=es0 / 10, ET0=et0 / 10), x.date)
    return Provider()


def leaf_area(params: dict, provider, agromanagement: list) -> pd.DataFrame:
    import pcse.models
    from pcse.base import ParameterProvider

    model = getattr(pcse.models, config.load()["simulation"]["model"])(
        ParameterProvider(cropdata=params["crop"], soildata=params["soil"], sitedata=params["site"]), provider,
        agromanagement)
    model.run_till_terminate()
    return pd.DataFrame(model.get_output())[["day", "LAI"]].dropna()


def expected(w: pd.DataFrame, lat: float, lon: float, elevation: float, agromanagement: list,
             event: date) -> np.ndarray:
    """Simulated indicator per period around the event."""
    st = status()
    if st["status"] == "blocked":
        raise Blocked("crop simulation is blocked: " + ", ".join(st["missing"]))
    c = config.load()["simulation"]
    params = json.loads((ROOT / c["parameter_file"]).read_text(encoding="utf-8"))
    lai = leaf_area(params, weather_provider(w, lat, lon, elevation), agromanagement)
    k = c["lai_to_indicator"]["extinction"]
    obs = pd.DataFrame({"date": lai.day, "value": 1 - np.exp(-k * lai.LAI), "sigma": 1.0, "source": "optical"})
    return indicator.binned(obs, event)[0]
