"""Index definitions, shared by Earth Engine (expression strings) and NumPy (tests, local rasters).

Inputs are surface reflectance (0-1). Native resolution decides the output grid:
B2, B3, B4, B8 are 10 m; B8A, B11 are 20 m. LSWI uses B8 averaged to the 20 m grid.
"""
from __future__ import annotations

import math

EXPRESSIONS = {
    "ndvi": "(B8 - B4) / (B8 + B4)",
    "evi": "2.5 * (B8 - B4) / (B8 + 6 * B4 - 7.5 * B2 + 1)",
    "ndwi": "(B3 - B8) / (B3 + B8)",        # McFeeters 1996: open water
    "ndmi": "(B8A - B11) / (B8A + B11)",    # canopy moisture, narrow NIR
    "lswi": "(B8 - B11) / (B8 + B11)",      # Xiao: surface water with vegetation, broad NIR
}
INDICES_10M = ("ndvi", "evi", "ndwi")
INDICES_20M = ("ndmi", "lswi")


def compute(name: str, **bands):
    return eval(EXPRESSIONS[name], {"__builtins__": {}}, bands)  # fixed expressions above, never user input


def linear_to_db(x: float | None) -> float | None:
    """Backscatter is averaged in linear power, then expressed in dB."""
    return 10 * math.log10(x) if x is not None and x > 0 else None
