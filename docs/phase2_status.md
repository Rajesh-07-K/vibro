# Phase 2 status: satellite, weather and geospatial pipeline

| Item | Status |
|---|---|
| Phase 2 implementation | **Complete** |
| Genuine field validation | **Pending**: no genuine field boundaries exist yet |
| Detailed review, optional integrations, further optimization | Deferred to the final review |
| Phase 3 | See [phase3_status.md](phase3_status.md) |

The pipeline has run on genuine satellite and weather data, for labelled test geometries only. Nothing here identifies floods or crop damage.

## Commands (PowerShell, from the project folder)

```powershell
.venv\Scripts\python scripts\pipeline.py run --area TEST-TVM-01 --season samba --season-year 2025-26
.venv\Scripts\python scripts\pipeline.py run --region TN-NGP-THIRUVAIMUR --start 2025-11-15 --end 2025-12-05
.venv\Scripts\python scripts\pipeline.py run --area TEST-TVM-01 --start 2025-11-15 --end 2025-12-05 --sources sentinel1_grd
.venv\Scripts\python scripts\pipeline.py raster --area TEST-TVM-01 --scene 20251031T045839_20251031T050946_T44PLS
.venv\Scripts\python scripts\pipeline.py availability CYC-2018-GAJA
.venv\Scripts\python scripts\pipeline.py status
```

For a genuine field, use `--field CODE`. It goes through the registry, so withdrawn consent blocks it. Its boundary is sent to
Earth Engine; NASA POWER receives only a location rounded to 0.1 degrees. Repeating a run fetches only what is missing.

## Sources and processing

| Source | Grid used | Values |
|---|---|---|
| Sentinel-1 GRD, `COPERNICUS/S1_GRD` | 10 m | VV and VH (averaged in linear power, stored in dB), incidence angle, orbit |
| Sentinel-2, `COPERNICUS/S2_SR_HARMONIZED` | 10 m: NDVI, EVI, NDWI. 20 m: NDMI, LSWI | cloud and shadow masked by scene classification and Cloud Score+ |
| Copernicus DEM GLO-30 | 30 m | elevation of the surface, including trees and buildings, not bare ground |
| ERA5-Land, NASA POWER | about 11 km, about 50 km | daily rain, temperature, radiation, wind, soil moisture (UTC days) |
| IMD | station CSV | `import-imd`, with a column mapping like `configs/imd_import.example.json` |

- Edge pixels are dropped by shrinking the field by half a pixel diagonal. A field too small for that is flagged.
- An observation is `usable` with at least 60% valid pixels and a minimum pixel count. Unusable ones are kept and flagged.
- NDWI is the open-water form (green and near infrared). LSWI uses the broad near-infrared band, NDMI the narrow one.
- Settings are in `configs/pipeline.json`. Changing one creates a new configuration id, so results never mix.
- Observations are in the `pipeline` schema. Season series are versioned Parquet files and clips are GeoTIFF, both in
  `data/processed` (not in Git), with a JSON summary beside each series. Gaps are reported, never filled.

## Seasons reconstructed

| Test area | Season | Radar scenes | Optical scenes (usable) | Longest optical gap |
|---|---|---|---|---|
| TEST-KVK-01 | samba 2025-26 | 18 | 50 (15) | 65 days |
| TEST-CTB-01 | samba 2025-26 | 18 | 50 (14) | 66 days |
| TEST-TVM-01 | samba 2025-26 | 18 | 50 (17) | 30 days |
| TEST-TVM-01 | samba 2018-19 | 17 | 17 (5) | 80 days |

Weather is complete for all 212 days in each. Test areas are 150 m cropland squares picked by `scripts/make_test_areas.py`.
They are not known to be paddy, or a single holding.

## Cyclones registered

All are `provisional` regional context. No field exposure is assumed. Scene dates per village are in
`data/metadata/event_availability.json`.

| Event | Dates | Date source |
|---|---|---|
| Gaja | 10-19 Nov 2018; landfall 16 Nov between Nagapattinam and Vedaranyam | IMD bulletin and report, search extracts only |
| Nivar | 22-27 Nov 2020; landfall near Puducherry, north of the pilots | IMD report |
| Burevi | 30 Nov-5 Dec 2020; heavy rain at Nagapattinam stations | IMD report |
| Ditwah | 26 Nov-3 Dec 2025; no Indian landfall confirmed | press and Wikipedia; no final IMD report found |

## Read before using the data

- **The November 2025 window contains two rain episodes.** At the test areas, both weather models put the heaviest rain on 28-29
  November, during Ditwah, not on 23-24 November. The window of `NGP-2025-11` (20-30 November) covers both. The event stays `provisional`.
- The two weather models often disagree on daily amounts. Neither measures a field; IMD station data is still needed.
- Compare radar only within one orbit: ascending and descending passes view the field from different sides.
- A fall in NDVI or radar backscatter also happens at harvest, ploughing and transplanting. It is not evidence of damage.
- Landsat, NISAR and coherence are not included. Optical gaps of up to 80 days may justify Landsat for 2018.

## Pending

Genuine field boundaries and validation, IMD station records, and an official source for Ditwah.
