# Phase 3 status: crop fingerprints and flood exposure

| Item | Status |
|---|---|
| Code, database, API, scripts | **Implemented and tested** |
| Paddy classifier | **Trained** on genuine field surveys from other countries; **not validated in the Cauvery Delta** |
| Growth stage, stress, flood, depth and duration rules | Implemented; thresholds are general values, **scientifically unvalidated** |
| Growth-stage model training and validation | **Blocked**: no accessible dataset links field boundaries to stage or transplanting dates |
| Validation in the delta | **Blocked**: needs SICKLE or genuine field records |
| Phase 4 | See [phase4_status.md](phase4_status.md) |

Results so far cover three *test* squares, which are not verified paddy fields. No result states or implies crop damage.

## Labels

SICKLE covers the delta and has the dates we need, but it is released through its authors' request form and its licence was
not found. It is **not used**. It describes crops, not flood damage. These surveys were used instead, all CC-BY 4.0:

| Survey (165-day window from) | Paddy | Other | Source |
|---|---|---|---|
| Sri Lanka, Maha (Oct 2020) and Yala (Apr 2021) | 160, 127 | 250, 250 | FAO WaPOR, [Zenodo 7593734](https://zenodo.org/records/7593734) |
| Madagascar, wet seasons (Nov 2017, Nov 2018) | 101, 158 | 250, 250 | JECAM-CIRAD, same record |
| Java, dry season (Jun 2023) | 56 | 162 | VITO, [Zenodo 18769612](https://zenodo.org/records/18769612) |
| India, rabi (Nov 2021) | 0 | 250 | AgriFieldNet, [doi 10.34911/rdnt.wu92p1](https://doi.org/10.34911/rdnt.wu92p1) |

India's 82 rice fields were left out: their curves show the crop ripe or harvested when the window opens. File hashes and
counts are in `data/metadata/label_sources.json`.

## Crop classifier results

XGBoost without rain is selected, but only narrowly. Selection score is the mean macro F1 over unseen countries that have
paddy: XGBoost 0.815, XGBoost with rain 0.812, Random Forest 0.810, Random Forest with rain 0.786.

Selected model, full season. The first four columns force an answer; the rest allow "insufficient evidence".

| Held out | Precision | Recall | F1 | Macro F1 | Paddy: called paddy / non-paddy / insufficient | Non-paddy: called paddy / non-paddy / insufficient |
|---|---|---|---|---|---|---|
| Nearby places (0.1 degree blocks) | 0.90 | 0.91 | 0.91 | 0.93 | 510 / 23 / 69 | 24 / 1236 / 152 |
| Another season and other blocks | 0.93 | 0.74 | 0.83 | 0.87 | 303 / 114 / 129 | 7 / 835 / 158 |
| **A whole country** | 0.80 | 0.61 | 0.69 | 0.79 | 140 / 203 / 259 | 63 / 1087 / 262 |

Unseen countries by date: macro F1 is 0.69 at 60 days, 0.79 at 90, 0.80 at 120 and 0.79 at 165. Read these before using it:

- **The unseen-country row is the closest guide to the delta, and it is weak.** In Sri Lanka, 189 of 287 paddy fields were
  confidently called non-paddy when Sri Lanka was left out. A "non-paddy" answer in the delta must not exclude a field.
- The variant was chosen on the unseen-country scores, so those are slightly optimistic.
- Classes were balanced by sampling, so precision will differ where paddy is more or less common.

Every variant's results, by country and cut-off, are in `intelligence.model_versions` and MLflow.

## Results on the test squares

| Event | CTB | KVK | TVM |
|---|---|---|---|
| Gaja 2018 | no signal | no signal | no signal |
| Nivar 2020 | no signal | no signal | no signal |
| Burevi 2020 | no signal | no signal | partial, 59% of pixels |
| October 2025 | no signal | water signal, stage unclear | no signal |
| November 2025 (provisional) | **water signal, stage unclear**, 0-24 days | no signal | partial, 35% of pixels |
| Ditwah 2025 | **water signal, stage unclear**, 0-24 days | no signal | partial, 39% of pixels |

"No signal" describes the satellite pass only: water between passes is missed. November 2025 and Ditwah overlap and share the
1 December pass. Depth is "insufficient evidence" throughout, because crop height was unknown wherever water was seen.

Village maps for November 2025 (1 December pass), water signal on mapped cropland: Chinnathumbur 227 ha, Thiruvaimur 227 ha,
Karuvelankadai 22 ha. Fields flooded on purpose for transplanting give the same signal, so these are not flood-damage areas.

## How it works

- **Features** use only observations up to the chosen date. Gaps stay empty; an optical gap over 80 days counts as no optical
  evidence, and radar alone may then decide.
- **Growth stage** comes from a transplanting window found in radar and optical curves. A window wider than 40 days gives
  "insufficient evidence". Floods and transplanting look alike, so heavy rain inside the window is flagged.
- **Fingerprints** are versioned and cannot be edited. One frozen for an event ends the day before it begins.
- **Stress** compares the field with its own earlier seasons at the same crop age. Without a transplanting estimate the
  differences are listed but decide nothing. No cause is named. Comparison between fields needs three similar fields; none exist yet.
- **Exposure** compares radar with the same orbit before the event, then weighs rain, terrain, historical water and stage.
  Water at transplanting is reported as possible routine irrigation.
- **Depth and duration** are ranges, or "insufficient evidence". Depth uses assumed crop heights unless a verified measurement exists.

## Commands (PowerShell, from the project folder)

```powershell
.venv\Scripts\python scripts\intelligence.py labels
.venv\Scripts\python scripts\intelligence.py extract
.venv\Scripts\python scripts\intelligence.py train
.venv\Scripts\python scripts\intelligence.py fingerprint --area TEST-CTB-01 --season samba --season-year 2025-26 --as-of 2026-02-13
.venv\Scripts\python scripts\intelligence.py fingerprint --area TEST-CTB-01 --event NGP-2025-11
.venv\Scripts\python scripts\intelligence.py exposure --area TEST-CTB-01 --event NGP-2025-11
.venv\Scripts\python scripts\intelligence.py map --region TN-NGP-CHINNATHUMBUR --event NGP-2025-11
.venv\Scripts\python scripts\intelligence.py status
.venv\Scripts\mlflow ui --backend-store-uri sqlite:///mlflow.db
```

`train` takes about 15 minutes the first time. Run `scripts\pipeline.py` for an area before its fingerprint. Settings are in
`configs/intelligence.json`. API: `/areas/{code}/fingerprints`, `/fingerprints/{id}`, `/areas/{code}/flood-exposure`, `/models`.
Models, features and maps are in `data/processed/intelligence` (not in Git).

## Needed from the project

1. SICKLE access through its request form, with written licence terms.
2. Genuine field boundaries with consent, transplanting dates, and measured flood depth and dates.
3. IMD station rainfall: the two weather models disagree by up to a factor of two.
