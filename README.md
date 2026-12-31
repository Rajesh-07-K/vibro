# VIBRO AI

Flood damage attribution and insurance decision support for paddy in the Cauvery Delta, Tamil Nadu.

**Phase 1** covers research, the development environment, the field registry and the ground-truth workflow.
It contains no satellite processing, model training, counterfactual prediction or dashboard.

Current state and open items: [docs/phase1_status.md](docs/phase1_status.md)

Phase 2 (satellite and weather pipeline) is implemented; genuine field validation is pending. Status and commands: [docs/phase2_status.md](docs/phase2_status.md)

Phase 3 (crop fingerprints and flood exposure) is implemented; it is not validated in the delta. Results, limits and commands: [docs/phase3_status.md](docs/phase3_status.md)

Phase 4 (counterfactual growth and experimental deficit attribution) is implemented; it currently answers "Cannot tell". Results, limits and commands: [docs/phase4_status.md](docs/phase4_status.md)

| Topic | Document |
|---|---|
| Install and run | [docs/installation.md](docs/installation.md) |
| Research review and gaps | [docs/research_review.md](docs/research_review.md) |
| Pilot villages | [docs/pilot_selection.md](docs/pilot_selection.md) |
| Flood events | [October 2025](docs/event_october_2025.md), [November 2025](docs/event_november_2025.md) |
| Datasets | [docs/dataset_plan.md](docs/dataset_plan.md) |
| Field procedure | [docs/ground_truth_procedure.md](docs/ground_truth_procedure.md) |
| Data dictionary | [docs/data_dictionary.md](docs/data_dictionary.md) |
| Data governance | [docs/governance/policy.md](docs/governance/policy.md) |

## Layout

`backend/vibro` API, models, validation · `frontend` React/Vite foundation · `database/migrations` Alembic ·
`scripts` setup, checks, imports · `configs` pilot regions · `data` raw, interim, processed, ground_truth, metadata ·
`tests` synthetic fixtures only · `pipelines`, `geospatial`, `models`, `experiments`, `notebooks`, `deployment`
reserved for later phases.
