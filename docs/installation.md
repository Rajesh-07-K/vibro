# Installation (Windows PowerShell)

Verified on Windows 11 with Python 3.11.9, Node 22.19, PostgreSQL 18.1 and PostGIS 3.6.1.
Run every command from the project root.

## 1. Python environment

```powershell
uv venv .venv --python 3.11
```
```powershell
uv pip install --python .venv\Scripts\python.exe -r requirements\dev.txt
```

`requirements\lock.txt` lists the exact versions that were tested.

## 2. Database

This machine has two PostgreSQL servers. Version 18 (port 5432) has the PostGIS files; version 14 (port 5433) does
not. The script uses version 18.

```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup_database.ps1
```

It reads the `postgres` password from `POSTGRES_PASSWORD` in `.env` if that line exists, otherwise from a hidden prompt.
Remove the line after setup: VIBRO connects as `vibro_app` and does not need it. The script then:

- creates the `vibro_app` role, which cannot create databases or roles;
- creates `vibro_ai` and `vibro_ai_test`, and enables PostGIS only in those two;
- writes `.env`, readable only by your Windows account, and creates `%USERPROFILE%\VibroEvidence`;
- applies the migrations and loads the pilot regions and flood events;
- saves three API keys to `%USERPROFILE%\VibroSecrets\api_keys.txt`. Move them to a password manager and delete the file.

It drops nothing, and stops if either database exists but was not created by the script. It is safe to re-run.
**Back up `.env` privately.** If the pseudonym secret is lost, farmer IDs cannot be regenerated.

## 3. Earth Engine

Credentials already exist on this machine for project `vibro-ai`. Only if a check reports an authentication error:

```powershell
.venv\Scripts\python.exe -c "import ee; ee.Authenticate()"
```

## 4. Check everything

```powershell
.venv\Scripts\python.exe scripts\check_environment.py
```
```powershell
.venv\Scripts\python.exe -m pytest
```

Tests use `vibro_ai_test` only and refuse any database whose name does not end in `_test`. Each test is rolled back.
Skip the network test with `-m "not earthengine and not live"`. Check the real database, read-only, with `-m live`.

## 5. Run

```powershell
.venv\Scripts\python.exe -m uvicorn vibro.api.main:app --app-dir backend --port 8000
```
```powershell
npm --prefix frontend install
```
```powershell
npm --prefix frontend run dev
```

API documentation: http://127.0.0.1:8000/docs (send the key as `X-API-Key`). Frontend: http://localhost:5173

## Troubleshooting

| Symptom | Fix |
|---|---|
| `PostGIS is not enabled in this database` | Run `setup_database.ps1`. |
| `Role vibro_app exists but .env is missing` | Restore `.env` from your backup. |
| `Database ... was not created by this script` | A database with that name already exists. Rename yours or ask before changing it. |
| `Port 5173 is already in use` | Stop the other dev server. |
