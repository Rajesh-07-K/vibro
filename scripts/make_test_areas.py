"""Choose one 150 m test square per pilot village by a fixed rule, for pipeline testing only.

Rule: on a 150 m UTM grid, the square nearest the village's interior point that lies wholly inside the village and is
entirely cropland in ESA WorldCover 2021. This does not show that it is paddy, one holding, or a real field boundary.
"""
import json

from _bootstrap import ROOT
from shapely.geometry import box, mapping, shape
from vibro.geo import _project
from vibro.pipeline import satellite

SIZE = 150
CODES = {"TN-NGP-KARUVELANKADAI": "TEST-KVK-01", "TN-NGP-CHINNATHUMBUR": "TEST-CTB-01",
         "TN-NGP-THIRUVAIMUR": "TEST-TVM-01"}


def main() -> None:
    import ee

    satellite.init()
    crop = ee.ImageCollection("ESA/WorldCover/v200").first().select("Map").eq(40)
    out = []
    for f in json.loads((ROOT / "data/metadata/pilot_regions.geojson").read_text(encoding="utf-8"))["features"]:
        village, region = _project(shape(f["geometry"]), 4326, 32644), f["properties"]["code"]
        c, (x0, y0, x1, y1) = village.representative_point(), village.bounds
        cells = [box(x, y, x + SIZE, y + SIZE) for x in range(int(x0 // SIZE) * SIZE, int(x1), SIZE)
                 for y in range(int(y0 // SIZE) * SIZE, int(y1), SIZE)]
        cells = sorted((g for g in cells if village.covers(g)), key=lambda g: g.centroid.distance(c))[:200]
        geoms = [_project(g, 32644, 4326) for g in cells]
        fc = ee.FeatureCollection([ee.Feature(satellite.to_ee(g), {"i": i}) for i, g in enumerate(geoms)])
        stats = satellite.with_retry(crop.reduceRegions(fc, ee.Reducer.min(), 10).getInfo)["features"]
        i = min(s["properties"]["i"] for s in stats if s["properties"].get("min") == 1)
        out.append({"type": "Feature", "geometry": mapping(geoms[i]), "properties": {
            "code": CODES[region], "pilot_region_code": region, "is_genuine_field": False,
            "notes": "TEST GEOMETRY, not a genuine field. 150 m square chosen by scripts/make_test_areas.py."}})
        print(CODES[region], "candidate", i, [round(v, 5) for v in geoms[i].centroid.coords[0]])
    (ROOT / "data/metadata/test_areas.geojson").write_text(
        json.dumps({"type": "FeatureCollection", "features": out}, indent=1) + "\n", encoding="utf-8")


main()
