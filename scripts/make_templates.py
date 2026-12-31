"""Regenerate the offline ground-truth templates and data dictionary from the validation schema."""
import csv
import enum
import types
import typing

from _bootstrap import ROOT
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation
from vibro.schemas import ObservationIn

OUT = ROOT / "data/ground_truth/templates"
DESCRIPTIONS = {
    "field_code": "Registered field ID. The field and its consent must exist before import.",
    "season": "Cropping season.",
    "season_year": "Agricultural year, e.g. 2026-27.",
    "observation_date": "Date of the visit (YYYY-MM-DD).",
    "observer_code": "Assigned observer code, e.g. SUR-001. Never a name.",
    "observer_role": "Role of the person making the observation.",
    "latitude": "WGS84 decimal degrees, read while standing in the field.",
    "longitude": "WGS84 decimal degrees, read while standing in the field.",
    "gps_accuracy_m": "Accuracy shown by the GPS app, in metres. Above 20 m is flagged.",
    "condition": "Overall class of the field on this date (see classes sheet).",
    "crop_variety": "Paddy variety as stated by the farmer or seed record.",
    "planting_date": "Transplanting date, or sowing date if direct seeded.",
    "growth_stage": "Dominant growth stage in the field.",
    "plant_height_cm": "Mean of at least 5 plants, soil to tip of the tallest leaf.",
    "flood_depth_min_cm": "Lowest standing-water depth in the field during the event. Fill with the maximum.",
    "flood_depth_max_cm": "Highest standing-water depth in the field during the event.",
    "flood_duration_min_days": "Shortest credible duration of standing flood water.",
    "flood_duration_max_days": "Longest credible duration of standing flood water.",
    "visible_damage_percent": "Share of the field area visibly damaged. Required for flood_exposed and damaged.",
    "visible_damage_description": "Lodging, yellowing, rotting, silt, and so on. No names or phone numbers.",
    "recovery_percent": "Share of previously damaged area now regrowing. Required for recovering.",
    "replanting_date": "Date replanted. Required for replanted.",
    "photo_filenames": "Geotagged photo file names separated by semicolons. Upload the files after import.",
    "officer_observations": "Remarks by the agriculture officer. No names or phone numbers.",
    "harvest_yield_kg_ha": "Measured crop-cut yield. Only when growth_stage is harvested.",
    "harvest_moisture_percent": "Grain moisture when weighed.",
}
CLASSES = [
    ("healthy", "Growth normal for its stage; no more than 10% visible damage."),
    ("stressed", "Growth below normal from a cause other than the flood (drought, pest, nutrients, salinity)."),
    ("flood_exposed", "Was under flood water; damage recorded even when it is 0."),
    ("damaged", "Visible crop damage on this date. State the cause in the description."),
    ("recovering", "Previously damaged and now regrowing."),
    ("replanted", "Crop re-established after loss."),
]


def kind(annotation) -> tuple[str, list[str]]:
    args = typing.get_args(annotation)
    if typing.get_origin(annotation) is typing.Literal:
        return "choice", list(args)
    if typing.get_origin(annotation) in (types.UnionType, typing.Union):
        return kind(next(a for a in args if a is not type(None)))
    if typing.get_origin(annotation) is typing.Annotated:
        return kind(args[0])
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return "choice", [m.value for m in annotation]
    return {"str": "text", "float": "number", "date": "date"}[annotation.__name__], []


rows = []
for name, f in ObservationIn.model_fields.items():
    k, choices = kind(f.annotation)
    lo = next((m.ge if hasattr(m, "ge") else m.gt for m in f.metadata if hasattr(m, "ge") or hasattr(m, "gt")), None)
    rows.append((name, k, "yes" if f.is_required() else "no", choices, DESCRIPTIONS[name], lo))
assert set(DESCRIPTIONS) == {r[0] for r in rows}

OUT.mkdir(parents=True, exist_ok=True)
with open(OUT / "ground_truth_template.csv", "w", newline="", encoding="utf-8-sig") as fh:
    csv.writer(fh).writerow([r[0] for r in rows])

wb = Workbook()
ws = wb.active
ws.title = "observations"
lists = wb.create_sheet("lists")
for i, (name, k, req, choices, desc, _) in enumerate(rows, start=1):
    col = get_column_letter(i)
    c = ws.cell(1, i, name)
    c.font = Font(bold=True, color="FFFFFF")
    c.fill = PatternFill("solid", fgColor="1F5C3A" if req == "yes" else "6B7B73")
    c.alignment = Alignment(wrap_text=True, vertical="center")
    ws.column_dimensions[col].width = max(14, len(name) + 3)
    if k == "choice":
        for j, v in enumerate(choices, start=1):
            lists.cell(j, i, v)
        dv = DataValidation(type="list", formula1=f"lists!${col}$1:${col}${len(choices)}", allow_blank=req == "no")
    elif k == "date":
        dv = DataValidation(type="date", operator="greaterThan", formula1="36526", allow_blank=True)
        for r in range(2, 502):
            ws[f"{col}{r}"].number_format = "yyyy-mm-dd"
    elif k == "number":
        dv = DataValidation(type="decimal", operator="between", formula1="-180", formula2="15000", allow_blank=True)
    else:
        for r in range(2, 502):
            ws[f"{col}{r}"].number_format = "@"
        dv = None
    if dv:
        dv.error, dv.showErrorMessage = f"Invalid {name}", True
        dv.prompt, dv.promptTitle, dv.showInputMessage = desc[:250], name[:32], True
        ws.add_data_validation(dv)
        dv.add(f"{col}2:{col}501")
ws.freeze_panes, ws.row_dimensions[1].height = "B2", 32
lists.sheet_state = "hidden"
for title, head, body, widths in (
    ("dictionary", ("column", "type", "required", "allowed values", "description"),
     [(n, k, r, ", ".join(c), d) for n, k, r, c, d, _ in rows], (28, 10, 10, 50, 90)),
    ("classes", ("condition", "meaning"), CLASSES, (18, 100)),
):
    sh = wb.create_sheet(title)
    sh.append(head)
    for b in body:
        sh.append(b)
    for c in sh[1]:
        c.font = Font(bold=True)
    for i, w in enumerate(widths, start=1):
        sh.column_dimensions[get_column_letter(i)].width = w
wb.save(OUT / "ground_truth_template.xlsx")

md = ["# Ground truth data dictionary", "",
      "Generated by `scripts/make_templates.py` from the import validation schema. Do not edit by hand.", "",
      "| Column | Type | Required | Allowed values | Description |", "|---|---|---|---|---|"]
md += [f"| `{n}` | {k} | {r} | {', '.join(c)} | {d} |" for n, k, r, c, d, _ in rows]
md += ["", "## Condition classes", "", "| Class | Meaning |", "|---|---|"] + [f"| `{a}` | {b} |" for a, b in CLASSES]
(ROOT / "docs/data_dictionary.md").write_text("\n".join(md) + "\n", encoding="utf-8")
print(f"wrote templates to {OUT}")
