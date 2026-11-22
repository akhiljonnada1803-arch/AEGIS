<#
.SYNOPSIS
  archive_fixes.ps1 - Archives applied_fixes.jsonl to data/backups/ and creates a clean log file.
.DESCRIPTION
  Safely rotates the simulation audit log without losing history:
  1. Creates data/backups/ if not present.
  2. Copies applied_fixes.jsonl to data/backups/applied_fixes_archive_<timestamp>.jsonl.
  3. Initializes a new, empty applied_fixes.jsonl.
#>

[CmdletBinding()]
param(
    [string]$RootDir = ""
)

if (-not $RootDir) {
    if ($PSScriptRoot) {
        $RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
    } else {
        $RootDir = (Get-Location).Path
    }
}

$FixesPath = Join-Path $RootDir "applied_fixes.jsonl"
$BackupsDir = Join-Path $RootDir "data\backups"

if (-not (Test-Path $FixesPath)) {
    Write-Warning "No applied_fixes.jsonl found at $FixesPath to archive."
    exit 0
}

if (-not (Test-Path $BackupsDir)) {
    New-Item -ItemType Directory -Path $BackupsDir -Force | Out-Null
}

$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$BackupPath = Join-Path $BackupsDir "applied_fixes_archive_$Timestamp.jsonl"

$Count = (Get-Content -Path $FixesPath).Count
Copy-Item -Path $FixesPath -Destination $BackupPath -Force
Clear-Content -Path $FixesPath -Force

Write-Host "✅ [ARCHIVED] Safely archived $Count records to:" -ForegroundColor Green
Write-Host "   $BackupPath" -ForegroundColor Cyan
Write-Host "   A new, clean applied_fixes.jsonl has been initialized." -ForegroundColor Gray

