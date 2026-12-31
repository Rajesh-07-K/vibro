import math

import pytest
from conftest import square
from pyproj import CRS, Proj
from shapely.geometry import Point, Polygon, mapping, shape
from vibro import geo


def test_area_matches_independent_utm_calculation():
    """Compare against a UTM planar area corrected by the point scale factor."""
    g = shape(square(size=0.01))
    utm = geo._project(g, 4326, 32644)
    k = Proj(CRS.from_epsg(32644)).get_factors(g.centroid.x, g.centroid.y).meridional_scale
    assert geo.geodesic_area_ha(g) == pytest.approx(utm.area / k**2 / 1e4, rel=1e-4)


def test_area_ignores_ring_orientation():
    g = shape(square())
    assert geo.geodesic_area_ha(Polygon(list(g.exterior.coords)[::-1])) == pytest.approx(geo.geodesic_area_ha(g))


def test_area_subtracts_holes():
    outer, hole = shape(square(size=0.01)), shape(square(0.002, 0.002, 0.004))
    g = Polygon(outer.exterior.coords, [hole.exterior.coords])
    assert geo.geodesic_area_ha(g) == pytest.approx(geo.geodesic_area_ha(outer) - geo.geodesic_area_ha(hole))


def test_reprojects_utm_to_wgs84():
    g = shape(square())
    utm = geo._project(g, 4326, 32644)
    n = geo.normalise_field(mapping(utm), "EPSG:32644")
    assert n.source_crs == "EPSG:32644"
    assert n.geometry.centroid.distance(g.centroid) < 1e-8


def test_drops_z():
    ring = [(x, y, 5.0) for x, y in square()["coordinates"][0]]
    assert not geo.normalise_field(mapping(Polygon(ring)), 4326).geometry.has_z


def _bowtie():
    (x0, y0), (x1, _), (_, y1) = square()["coordinates"][0][:3]
    return Polygon([(x0, y0), (x1, y1), (x1, y0), (x0, y1)])


@pytest.mark.parametrize("geom,crs,msg", [
    (mapping(_bowtie()), 4326, "invalid geometry"),
    (mapping(Point(79.6, 10.6)), 4326, "expected Polygon"),
    (mapping(Polygon([(y, x) for x, y in square()["coordinates"][0]])), 4326, "swapped"),
    (mapping(Polygon([(0, 0), (1, 0), (1, 1)])), 4326, "outside the Cauvery Delta"),
    (square(), "EPSG:999999", "unknown CRS"),
    ({"type": "Polygon"}, 4326, "malformed"),
    (square(size=0.00001), 4326, "field area"),
    (square(-0.1, 0, 0.05), 4326, "field area"),
])
def test_rejects_bad_geometry(geom, crs, msg):
    with pytest.raises(geo.GeometryError, match=msg):
        geo.normalise_field(geom, crs)


def test_flags_area_mismatch():
    n = geo.normalise_field(square(), 4326, reported_area_ha=3.0)
    assert any(f.startswith("reported_area_mismatch") for f in n.flags)
    assert not geo.normalise_field(square(), 4326, reported_area_ha=n.area_ha * 1.1).flags


def test_distance():
    g = shape(square())
    assert geo.distance_m(g.centroid, g) == 0
    x, y = square()["coordinates"][0][0]
    assert geo.distance_m(Point(x - 0.001, y), g) == pytest.approx(
        6378137 * math.cos(math.radians(y)) * math.radians(0.001), rel=0.01)
