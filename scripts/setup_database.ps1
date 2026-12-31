<#
.SYNOPSIS
  Creates the vibro_ai and vibro_ai_test databases with PostGIS, a restricted app role, .env, and the schema.
.DESCRIPTION
  Touches only the vibro_app role and the vibro_ai / vibro_ai_test databases. It never drops anything and stops
  if either database already exists without having been created by this script. Safe to re-run.
  The postgres password comes from POSTGRES_PASSWORD in .env if present, otherwise from a hidden prompt. It is kept
  only in this process and never written anywhere.
#>
param(
  [string]$DbHost = 'localhost',
  [int]$Port = 5432,
  [string]$Superuser = 'postgres',
  [string]$PgBin = 'C:\Program Files\PostgreSQL\18\bin',
  [string]$EvidenceDir = (Join-Path $env:USERPROFILE 'VibroEvidence'),
  [string]$EnvFile = '',
  [string]$KeyFile = (Join-Path $env:USERPROFILE 'VibroSecrets\api_keys.txt')
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
if (-not $EnvFile) { $EnvFile = Join-Path $root '.env' }
$python = Join-Path $root '.venv\Scripts\python.exe'
$psql = Join-Path $PgBin 'psql.exe'
$marker = 'VIBRO AI managed database'
foreach ($p in $python, $psql) { if (-not (Test-Path $p)) { throw "Not found: $p" } }

function Invoke-Sql([string]$Sql, [string]$Database = 'postgres') {
  # SQL travels over stdin so secrets never appear in the process list.
  $out = $Sql | & $psql -X -w -q -A -t -v ON_ERROR_STOP=1 -h $DbHost -p $Port -U $Superuser -d $Database -f -
  if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL rejected the command (see the message above).' }
  return ($out -join "`n").Trim()
}

$envLines = @(if (Test-Path $EnvFile) { [IO.File]::ReadAllLines($EnvFile) })
$ownPassword = -not $env:PGPASSWORD
if ($ownPassword) {
  $line = $envLines | Where-Object { $_ -match '^\s*POSTGRES_PASSWORD\s*=' } | Select-Object -First 1
  if ($line) { $env:PGPASSWORD = ($line -replace '^[^=]*=', '').Trim().Trim('"', "'") }
}
try {
  if (-not $env:PGPASSWORD) {
    $sec = Read-Host "Password for PostgreSQL user '$Superuser' on ${DbHost}:$Port" -AsSecureString
    $env:PGPASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR(
      [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
  }
  if ((Invoke-Sql "select count(*) from pg_available_extensions where name='postgis'") -ne '1') {
    throw "PostGIS is not installed for the server on port $Port."
  }

  $databases = 'vibro_ai', 'vibro_ai_test'
  $missing = @()
  foreach ($db in $databases) {
    $note = Invoke-Sql "select coalesce(shobj_description(oid,'pg_database'),'(none)') from pg_database where datname='$db'"
    if (-not $note) { $missing += $db }
    elseif ($note -ne $marker) { throw "Database $db exists but was not created by this script. Nothing was changed." }
  }
  $roleExists = (Invoke-Sql "select count(*) from pg_roles where rolname='vibro_app'") -eq '1'
  # A .env that holds only the admin password is extended, not replaced.
  $envExists = [bool]($envLines -match '^VIBRO_DATABASE_URL=')
  if ($roleExists -and -not $envExists) {
    throw "Role vibro_app exists but $EnvFile is missing. Restore .env from your backup; its pseudonym secret cannot be regenerated."
  }
  if (-not $roleExists -and $envExists) { throw "$EnvFile already exists. Move it aside, then re-run." }

  if (-not $roleExists) {
    $s = & $python (Join-Path $PSScriptRoot 'generate_secrets.py') | ConvertFrom-Json
    if ($LASTEXITCODE -ne 0) { throw 'Could not generate secrets.' }
    $bytes = New-Object byte[] 24
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $appPw = -join ($bytes | ForEach-Object { $_.ToString('x2') })
    $base = "postgresql+psycopg://vibro_app:$appPw@${DbHost}:$Port"
    $lines = $envLines + @(
      "VIBRO_DATABASE_URL=$base/vibro_ai"
      "VIBRO_TEST_DATABASE_URL=$base/vibro_ai_test"
      'VIBRO_EE_PROJECT=vibro-ai'
      "VIBRO_EVIDENCE_DIR=$($EvidenceDir -replace '\\','/')"
      "VIBRO_PSEUDONYM_SECRET=$($s.pseudonym_secret)"
      "VIBRO_API_KEY_HASHES=$($s.hashes | ConvertTo-Json -Compress)"
      'VIBRO_ALLOW_SYNTHETIC=false'
      'VIBRO_CORS_ORIGINS=["http://localhost:5173"]'
    )
    Invoke-Sql "create role vibro_app login nosuperuser nocreatedb nocreaterole password '$appPw'" | Out-Null
    # No BOM: python-dotenv would otherwise misread the first variable.
    [IO.File]::WriteAllText($EnvFile, ($lines -join "`n") + "`n", (New-Object Text.UTF8Encoding $false))
    & icacls $EnvFile /inheritance:r /grant:r "${env:USERNAME}:F" | Out-Null
  }
  foreach ($db in $missing) {
    Invoke-Sql "create database $db owner vibro_app encoding 'UTF8' template template0" | Out-Null
    Invoke-Sql "comment on database $db is '$marker'; revoke connect, temporary on database $db from public;" | Out-Null
    Write-Host "created database $db"
  }
  foreach ($db in $databases) { Invoke-Sql 'create extension if not exists postgis' $db | Out-Null }

  if (-not (Test-Path $EvidenceDir)) {
    New-Item -ItemType Directory $EvidenceDir | Out-Null
    & icacls $EvidenceDir /inheritance:r /grant:r "${env:USERNAME}:(OI)(CI)F" | Out-Null
  }
}
finally { if ($ownPassword) { Remove-Item Env:PGPASSWORD -ErrorAction SilentlyContinue } }

$env:VIBRO_DATABASE_URL = ((Get-Content $EnvFile) -match '^VIBRO_DATABASE_URL=')[0].Substring(19)
Push-Location $root
try {
  & $python -m alembic upgrade head
  if ($LASTEXITCODE -ne 0) { throw 'Migration failed.' }
  & $python scripts\pilot_regions.py load
  if ($LASTEXITCODE -ne 0) { throw 'Loading the shortlisted regions failed.' }
}
finally { Pop-Location; Remove-Item Env:VIBRO_DATABASE_URL }

Write-Host "`nDatabase ready. Back up $EnvFile somewhere private: it holds the pseudonym secret."
if ($s) {
  $dir = Split-Path $KeyFile -Parent
  if (-not (Test-Path $dir)) { New-Item -ItemType Directory $dir | Out-Null }
  $text = ($s.keys.PSObject.Properties | ForEach-Object { "$($_.Name): $($_.Value)" }) -join "`r`n"
  [IO.File]::WriteAllText($KeyFile, $text)
  & icacls $KeyFile /inheritance:r /grant:r "${env:USERNAME}:F" | Out-Null
  Write-Host "API keys saved to $KeyFile. Move them to a password manager, then delete that file."
}
