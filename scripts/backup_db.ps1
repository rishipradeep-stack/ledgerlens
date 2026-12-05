<#
.SYNOPSIS
Creates a timestamped compressed PostgreSQL custom dump and prunes backups older than 7 days.
#>
param(
    [string]$DatabaseUrl = $env:DATABASE_URL,
    [string]$BackupDir = (Join-Path $PSScriptRoot "..\backups"),
    [int]$RetentionDays = 7
)

$ErrorActionPreference = "Stop"
if (-not $DatabaseUrl) {
    $DatabaseUrl = "postgresql://postgres:postgres@127.0.0.1:44322/postgres"
}

New-Item -ItemType Directory -Path $BackupDir -Force | Out-Null
$timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$outFile = Join-Path $BackupDir "ledgerlens_$timestamp.dump"

$pgDump = Get-Command pg_dump -ErrorAction SilentlyContinue
if ($pgDump) {
    & $pgDump.Source --format=custom --compress=9 --no-owner --no-privileges --dbname="$DatabaseUrl" --file="$outFile"
} else {
    # Fallback for local Windows dev when pg_dump runs inside the Supabase Postgres container.
    $container = (docker ps --filter "name=supabase_db_" --format "{{.Names}}" | Select-Object -First 1)
    if (-not $container) {
        throw "Neither pg_dump nor a running supabase_db_* container was found."
    }
    cmd /c "docker exec $container pg_dump -U postgres -d postgres --format=custom --compress=9 --no-owner --no-privileges > `"$outFile`""
}

if (-not (Test-Path $outFile) -or (Get-Item $outFile).Length -eq 0) {
    throw "Backup failed: $outFile is missing or empty."
}

$cutoff = (Get-Date).AddDays(-$RetentionDays)
Get-ChildItem -Path $BackupDir -Filter "ledgerlens_*.dump" |
    Where-Object { $_.LastWriteTime -lt $cutoff } |
    Remove-Item -Force

Write-Output "Backup created: $outFile ($((Get-Item $outFile).Length) bytes)"
