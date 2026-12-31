"""The shipped shortlist must stay consistent with its verified boundary source."""
import json

import pytest
from shapely.geometry import shape
from vibro.config import ROOT
from vibro.geo import geodesic_area_ha, to_multipolygon

CFG = json.loads((ROOT / "configs/pilot_regions.json").read_text(encoding="utf-8"))["regions"]
FC = json.loads((ROOT / "data/metadata/pilot_regions.geojson").read_text(encoding="utf-8"))["features"]


def test_geojson_matches_config():
    assert {(r["code"], r["lgd_village_code"]) for r in CFG} == {
        (f["properties"]["code"], f["properties"]["lgd_village_code"]) for f in FC}


@pytest.mark.parametrize("f", FC, ids=lambda f: f["properties"]["code"])
def test_boundary_is_valid_and_sourced(f):
    mp, _ = to_multipolygon(f["geometry"], 4326)
    assert 50 < geodesic_area_ha(mp) < 5000 and shape(f["geometry"]).is_valid
    assert f["properties"]["source_url"] and f["properties"]["source_licence"] and f["properties"]["retrieved_at"]
