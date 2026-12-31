"""Geometry normalisation and validation. Pure functions: no database access."""
from __future__ import annotations

from dataclasses import dataclass, field

import shapely
from pyproj import CRS, Geod, Transformer
from pyproj.exceptions import CRSError
from shapely.geometry import MultiPolygon, Point, Polygon, shape
from shapely.geometry.base import BaseGeometry
from shapely.validation import explain_validity

GEOD = Geod(ellps="WGS84")
# Generous envelope around the Cauvery Delta (lon_min, lat_min, lon_max, lat_max).
DELTA_BOUNDS = (78.5, 10.0, 80.0, 11.8)
MIN_FIELD_HA, MAX_FIELD_HA = 0.005, 50.0
DUPLICATE_IOU = 0.90      # same field digitised twice
OVERLAP_FRACTION = 0.05   # share of the smaller field; below this is digitising noise
AREA_MISMATCH = 0.20      # reported vs geodesic area


class GeometryError(ValueError):
    pass


@dataclass
class NormalisedField:
    geometry: MultiPolygon
    centroid: Point
    area_ha: float
    source_crs: str
    flags: list[str] = field(default_factory=list)


def _project(geom: BaseGeometry, src, dst) -> BaseGeometry:
    return shapely.transform(geom, Transformer.from_crs(src, dst, always_xy=True).transform, interleaved=False)


def geodesic_area_ha(geom: BaseGeometry) -> float:
    """Ellipsoidal area: unlike a planar projection, free of scale distortion."""
    return abs(GEOD.geometry_area_perimeter(shapely.orient_polygons(geom))[0]) / 10_000


def distance_m(point: Point, geom: BaseGeometry) -> float:
    """Geodesic distance from a WGS84 point to a geometry (0 when inside)."""
    if geom.covers(point):
        return 0.0
    aeqd = CRS.from_proj4(f"+proj=aeqd +lat_0={point.y} +lon_0={point.x} +datum=WGS84 +units=m")
    local = _project(geom, 4326, aeqd)
    return float(local.distance(Point(0, 0)))


def to_multipolygon(geom: BaseGeometry | dict, crs: str | int | CRS) -> tuple[MultiPolygon, str]:
    """Validate a polygon and return it as a 2D WGS84 MultiPolygon plus its original CRS."""
    if isinstance(geom, dict):
        try:
            geom = shape(geom)
        except Exception as e:  # shapely raises several types on malformed GeoJSON
            raise GeometryError(f"malformed geometry: {e}") from e
    if geom is None or geom.is_empty:
        raise GeometryError("geometry is empty")
    if not isinstance(geom, (Polygon, MultiPolygon)):
        raise GeometryError(f"expected Polygon or MultiPolygon, got {geom.geom_type}")
    if not geom.is_valid:
        # Never silently repaired: a repaired outline may not be the surveyed one.
        raise GeometryError(f"invalid geometry: {explain_validity(geom)}")
    try:
        src = CRS.from_user_input(crs)
    except CRSError as e:
        raise GeometryError(f"unknown CRS {crs!r}") from e
    geom = shapely.force_2d(geom)
    if src != CRS.from_epsg(4326):
        geom = _project(geom, src, 4326)
        if not geom.is_valid:
            raise GeometryError("geometry became invalid after reprojection to EPSG:4326")
    x0, y0, x1, y1 = geom.bounds
    bx0, by0, bx1, by1 = DELTA_BOUNDS
    if not (bx0 <= x0 and x1 <= bx1 and by0 <= y0 and y1 <= by1):
        swapped = bx0 <= y0 and y1 <= bx1 and by0 <= x0 and x1 <= by1
        hint = "; latitude and longitude look swapped" if swapped else "; check the CRS"
        raise GeometryError(f"geometry lies outside the Cauvery Delta{hint}")
    mp = geom if isinstance(geom, MultiPolygon) else MultiPolygon([geom])
    return mp, src.to_string()


def normalise_field(geom, crs, reported_area_ha: float | None = None) -> NormalisedField:
    mp, src = to_multipolygon(geom, crs)
    area = geodesic_area_ha(mp)
    if not MIN_FIELD_HA <= area <= MAX_FIELD_HA:
        raise GeometryError(f"field area {area:.4f} ha is outside {MIN_FIELD_HA}-{MAX_FIELD_HA} ha")
    flags = []
    if len(mp.geoms) > 1:
        flags.append("multipart_boundary")
    if reported_area_ha is not None and abs(reported_area_ha - area) / area > AREA_MISMATCH:
        flags.append(f"reported_area_mismatch: reported {reported_area_ha:.3f} ha, computed {area:.3f} ha")
    # representative_point is always inside, unlike the centroid of a concave field
    return NormalisedField(mp, mp.representative_point(), area, src, flags)


def overlap(a: BaseGeometry, b: BaseGeometry) -> tuple[float, float]:
    """(intersection over union, intersection over the smaller area)."""
    inter = a.intersection(b).area
    if inter == 0:
        return 0.0, 0.0
    return inter / a.union(b).area, inter / min(a.area, b.area)
