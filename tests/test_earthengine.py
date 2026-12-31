import pytest


@pytest.mark.earthengine
def test_authentication_and_catalogue():
    import ee
    from vibro.config import Settings

    try:
        ee.Initialize(project=Settings(database_url="unused").ee_project)
    except ee.EEException as e:
        pytest.fail(f"Earth Engine is not authenticated: {e}")
    ee.data.setDeadline(30_000)
    n = (ee.ImageCollection("COPERNICUS/S1_GRD").filterBounds(ee.Geometry.Point([79.63, 10.63]))
         .filterDate("2025-11-01", "2025-12-01").size().getInfo())
    assert n > 0
