# Phase 1 completion report (31 December 2026)

**Infrastructure is complete. Phase 1 as a whole stays open** until the pilot villages are finally confirmed and initial
genuine field records are validated.

| Criterion | State | Evidence or blocker |
|---|---|---|
| Development environment | **Complete** | Every check in `check_environment.py` passed |
| Dedicated PostGIS database | **Complete** | `vibro_ai`: PostgreSQL 18.1, PostGIS 3.6.1, migration 0002 |
| Field registry | **Complete** (empty) | Tested through the API and file imports |
| Ground truth workflow | **Complete** (empty) | Tested. Consent form still needs expert review before use |
| Pilot region | **Provisional** | Identity and boundaries verified. Final confirmation pending |
| Initial genuine field records | **PENDING** | None exist. Needs consent and verified evidence |

## Test results on the actual PostgreSQL server

| Run | Result |
|---|---|
| Full suite against `vibro_ai_test`, including live Earth Engine | 69 passed |
| Database suites against `vibro_ai` itself, every test rolled back | 31 passed; row counts of all 11 tables unchanged |
| Read-only checks of `vibro_ai` (`pytest -m live`) | 4 passed |
| Migration drift check | No differences |
| Existing databases on the server | Unchanged. Added: `vibro_ai`, `vibro_ai_test`, role `vibro_app` |

`vibro_ai` holds 3 provisional regions, 2 provisional events ([October](event_october_2025.md) and
[November](event_november_2025.md) 2025) and 1 data source. It holds no farmers, consents, fields or
observations. Test records are synthetic. The suite refuses `vibro_ai` by default, and always once it contains fields.

## Remaining work

**Project owner**
1. Move the API keys from `%USERPROFILE%\VibroSecrets\api_keys.txt` to a password manager, then delete the file.
2. Back up `.env` privately. Its pseudonym secret cannot be regenerated.
3. Change the `postgres` password. VIBRO does not store or need it after setup.
4. Confirm village names and limits with each VAO, then finally confirm the regions.
5. Collect consents, then field records.

**External permissions:** adangal and October 2025 loss enumeration (Revenue and Agriculture departments); insurer data
agreement; SICKLE access and licence; ethics approval if the institution requires it.

**Experts:** a Tamil-speaking agriculture officer for the consent and observation forms; an agronomist for sample size,
damage classes and matching of comparison fields; a legal reviewer for data protection.

## Known limitations

- No pilot village is tied to October 2025 by any source found. Only Karuvelankadai is tied to November, by one press
  report without official attribution.
- Citations were matched to Crossref records but not read in full.
- API keys identify roles, not people. Observation values cannot be corrected through the API, only their verification
  status.
- Deleting data after consent ends is a manual step.

Phase 2 implementation is complete; see [phase2_status.md](phase2_status.md). Genuine field validation is still pending.
