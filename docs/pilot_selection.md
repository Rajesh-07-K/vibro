# Pilot regions

**Status: provisionally confirmed by the project owner on 31 December 2026.** The registry stores the three villages as
`provisional` and refuses field records until each is finally confirmed.

## Verified identity

All three are in Nagapattinam district and match one LGD polygon each.

| Pilot | LGD code | LGD spelling | Taluk / block | Area | Paddy, Rabi 2024 (official) |
|---|---|---|---|---|---|
| Karuvelankadai | 637695 | Karuvalangadai (panchayat: Karuvelankadai) | Nagapattinam / Nagappattinam | 297 ha | 113.3 ha (38%) |
| Chinnathumbur | 637746 | Chinathumboor (panchayat: Chinnathumbur) | Kilvelur / Keelaiyur | 836 ha | 449.5 ha (54%) |
| Thiruvaimur | 637779 | Thiruvaimur (panchayat: Thiruvoimoore) | Thirukkuvalai / Keelaiyur | 572 ha | 443.1 ha (77%) |

Paddy area: Tamil Nadu Agriculture Department digital crop survey, village-wise report
([Nagapattinam][d1], [Kilvelur][d2], [Thirukkuvalai][d3]), read on 31 Dec 2026. Shares are paddy area divided by LGD
polygon area. The survey lists Chinnathumbur as "Sinnathumbur"; the match is by name and taluk, so confirm it with the VAO.

**Karuvelankadai has the least paddy.** Its small paddy area limits how many independent fields can be sampled.

## What the evidence supports

See [event_october_2025.md](event_october_2025.md). In short: October 2025 waterlogging is reported for the *district*.
No report found names any pilot village for October. Karuvelankadai is named in a [November 2025](event_november_2025.md) report. **No village is
classified as affected or unaffected.**

## Where to look for comparison fields

These neighbours share a boundary or nearly so and have a high paddy share. They are **search areas, not controls**.

| Pilot | Neighbour (LGD) | Paddy, Rabi 2024 |
|---|---|---|
| Karuvelankadai | Orauthur (637696) | 351.5 of 486 ha (72%) |
| Chinnathumbur | Thanilappadi (637745) | 274.1 of 321 ha (85%) |
| Chinnathumbur | Ottathattai (637749) | 188.4 of 215 ha (88%) |
| Thiruvaimur | Keeramber (637782) | 298.2 of 388 ha (77%) |
| Thiruvaimur | Ettugudi (637780) | 349.1 of 435 ha (80%) |

Look inside the pilot villages too: higher fields there may have stayed dry. Figures and links are in
`data/metadata/official_paddy_area_rabi_2024.csv`.

A field becomes `treatment` or `control` only when all of these exist **for that field**:

1. active farmer consent and a surveyed boundary;
2. a verified observation, dated on or after the event began, of water or its absence;
3. a written basis and the name code of the person who verified it.

Controls should also match on variety, planting date, irrigation, soil and elevation. The database rejects a role without
an observation, basis and verifier, every new field is `undetermined`, and no village-level role exists.

Because the event was over a year ago, field visits cannot observe it. Evidence must come from dated photographs, officer
inspection records, claim surveys, or farmer recall. Recall is weaker, so mark such observations `farmer_reported`.

## Agricultural records

| Record | Source | State |
|---|---|---|
| Village paddy area | Digital crop survey (links above) | Obtained for Rabi 2024 |
| October 2025 crop area | Same portal, 2025-26 season | Not found in the seasons listed |
| Patta, chitta, A-register, field sketch | [Tamil Nadu e-services](https://eservices.tn.gov.in/eservicesnew/help.html), by survey number | Needs survey numbers; contains owner names, so keep out of this system |
| Adangal (crop by survey number and season) | Village Administrative Officer | Request needed |
| October 2025 loss enumeration | Agriculture and Revenue departments | Request needed |

## Boundaries

LGD / Bharatmaps layer, republished by DataMeet contributors
([release](https://github.com/ramSeraph/indian_admin_boundaries/releases/tag/villages), stated as CC0 1.0). Provenance is
stored in `data/metadata/pilot_regions.geojson`. These are administrative outlines, not cadastral ones.

## Final confirmation

After the VAO confirms the names and limits, run once per village:

```powershell
.venv\Scripts\python.exe scripts\pilot_regions.py confirm TN-NGP-THIRUVAIMUR --by "YOUR CODE"
```

## Earlier shortlist

Komal, Athanur (Thiruvarur) and Pannaitheru (Nagapattinam) were shortlisted first and replaced by the owner's choice.

[d1]: https://www.tnagrisnet.tn.gov.in/ARS/dcs/reportVillageWise/2/Nagapattinam/Nagapattinam
[d2]: https://www.tnagrisnet.tn.gov.in/ARS/dcs/reportVillageWise/2/Nagapattinam/Kilvelur
[d3]: https://www.tnagrisnet.tn.gov.in/ARS/dcs/reportVillageWise/2/Nagapattinam/Thirukkuvalai
