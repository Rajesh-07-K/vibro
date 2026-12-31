# Ground truth procedure

## Before the visit

1. Finally confirm the pilot region.
2. Explain the consent form in Tamil and have the farmer sign it. Keep the paper form locked away, off this computer.
3. Create the farmer ID from the form's serial number. The number is typed at a hidden prompt and not saved:
   ```powershell
   .venv\Scripts\python.exe scripts\farmer_id.py
   ```
4. Record the consent with `POST /consents`, then register the field. The registry refuses fields without active consent.

## Sampling

Cover all six condition classes, plus comparison fields with a similar variety and planting date that did not flood. An
agronomist should set the sample size. Visit each field before the flood where possible, soon after water recedes, two to
four weeks later, and at harvest. Never leave out a field because it recovered.

## In the field

1. Walk the boundary with a GPS app and save it as GeoJSON or GeoPackage, with the CRS set.
2. Stand inside the field for the observation point. Wait for an accuracy of 10 m or better.
3. Take photos with location switched on: one wide, one of the canopy, one of the damage. Avoid faces and house numbers.
4. Measure the height of at least 5 plants.
5. Record depth and duration as ranges. Say in the description whether they were measured, seen as water marks, or
   reported by the farmer.
6. Leave unknown values blank. Do not estimate to fill a cell.

Field files need these properties: `field_code, survey_number, village, district, pilot_region_code, farmer_id, season,
season_year`; optional: `cultivated_area_ha, irrigation, variety, planting_date`.

## Import

Fill in `data/ground_truth/templates/ground_truth_template.xlsx` (or the CSV) and save the copy under
`data/ground_truth/incoming`, which Git ignores. The first command is a dry run; `--commit` saves.

```powershell
.venv\Scripts\python.exe scripts\import_data.py observations data\ground_truth\incoming\FILE.xlsx --source "CAMPAIGN NAME"
```
```powershell
.venv\Scripts\python.exe scripts\import_data.py observations data\ground_truth\incoming\FILE.xlsx --source "CAMPAIGN NAME" --commit
```

An import saves every row or none. Errors name the spreadsheet row. Upload photos afterwards with
`POST /observations/{id}/evidence`; the server checks photo GPS against the field boundary.

## Verification

Records start as `unverified`, or `needs_review` if a check raised a flag. A second person, ideally an agriculture officer
or agronomist, reviews flags before a field is marked `verified`. Set the result with `POST /observations/{id}/verification`. Other
observation values cannot be corrected through the API yet, so fix the sheet before committing.

Only after that can a field be marked treatment or control for an event, with `PUT /fields/{code}/exposure`. See
[pilot_selection.md](pilot_selection.md).
