# Data governance policy

Project policy, **not legal advice**. Have it reviewed against the Digital Personal Data Protection Act, 2023 before
collecting data from farmers.

| Topic | Rule | Enforced by |
|---|---|---|
| Identity | No names, phone numbers, Aadhaar or bank details in the system. Farmers appear as `FRM-` IDs | No such columns; ID format check; long numbers rejected in free text |
| Pseudonyms | Keyed hash of the paper form's serial number | Secret in `.env`; the link is kept on paper only |
| Consent | A field needs active consent that covers `research`; photos need `photo_evidence` | Checked on every registration, import and upload |
| Withdrawal | Takes effect immediately: the field and its records disappear from every read | Consent filter on all reads |
| Access | Viewer: village, area, location rounded to about 1 km. Editor: full record. Admin: region decisions, retention | API key roles; only key hashes stored |
| Corrections | Reason and author required; old and new values kept | Append-only table, protected by a database trigger |
| Provenance | Every record names its source; synthetic data is refused outside tests | Required foreign key; `VIBRO_ALLOW_SYNTHETIC=false` |
| Evidence | Stored outside the repository, named by content hash, checked when read | Type, size and integrity checks |

## Retention

Consent lasts for the period on the form. `GET /retention-due` lists fields whose consent has ended. A person then deletes
or anonymises them within the period promised on the form. **Nothing is deleted automatically**, so review the list monthly
and record each deletion.

## Limits to know about

- Survey numbers and exact boundaries can identify a farmer when combined with public land records. Treat full exports as
  personal data.
- Photo GPS metadata is kept in the stored original, so evidence is limited to editors.
- API keys identify a role, not a person; `corrected_by` is self-declared. Individual accounts are needed before outside
  users get access.
- The local API uses plain HTTP. Do not expose it to a network without TLS.
- Disk encryption (BitLocker or device encryption) and backups are your responsibility.

If data is lost or exposed: stop the API, rotate keys and the database password, record what was affected, and tell the
farmers and partner institutions concerned.
