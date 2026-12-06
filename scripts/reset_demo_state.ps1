<#
.SYNOPSIS
  reset_demo_state.ps1 - Resets incident response demo state to clean baseline.
.DESCRIPTION
  1. Backs up current memory/memory.json to data/backups/memory_backup_<timestamp>.json.
  2. Backs up applied_fixes.jsonl to data/backups/applied_fixes_archive_<timestamp>.jsonl, then initializes a clean (0-line) applied_fixes.jsonl.
  3. Restores memory/baseline_memory.json as memory/memory.json.
  4. Moves generated report.md and escalation_summary.md from data/incidents/*/ into data/backups/reports_<timestamp>/.
  5. Supports -DryRun to preview operations without modifying files.
#>

[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$RootDir = "",
    [ValidateSet("seeded", "empty")]
    [string]$MemoryMode = "seeded"
)

if (-not $RootDir) {
    if ($PSScriptRoot) {
        $RootDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
    }
    else {
        $RootDir = (Get-Location).Path
    }
}

$Timestamp = Get-Date -Format "yyyyMMdd_HHmmss"
$BackupsDir = Join-Path $RootDir "data\backups"
$MemoryFile = Join-Path $RootDir "memory\memory.json"
$BaselineMemory = Join-Path $RootDir "memory\baseline_memory.json"
$FixesFile = Join-Path $RootDir "applied_fixes.jsonl"
$ValidationsFile = Join-Path $RootDir "validations.jsonl"
$IncidentsDir = Join-Path $RootDir "data\incidents"

Write-Host "====================================================================" -ForegroundColor Cyan
Write-Host "  Incident Response Demo State Reset $(if ($DryRun) { '[DRY RUN]' })" -ForegroundColor Cyan
Write-Host "====================================================================" -ForegroundColor Cyan

if (-not (Test-Path $BackupsDir) -and -not $DryRun) {
    New-Item -ItemType Directory -Path $BackupsDir -Force | Out-Null
}

# 1. Back up memory.json
if (Test-Path $MemoryFile) {
    $MemBackup = Join-Path $BackupsDir "memory_backup_$Timestamp.json"
    if ($DryRun) {
        Write-Host "[DRY RUN] Would copy $MemoryFile -> $MemBackup" -ForegroundColor Yellow
    }
    else {
        Copy-Item -Path $MemoryFile -Destination $MemBackup -Force
        Write-Host "✅ [BACKUP] Backed up memory.json -> $MemBackup" -ForegroundColor Green
    }
}
else {
    Write-Warning "No existing memory.json found."
}

# 2. Archive and reset applied_fixes.jsonl
if (Test-Path $FixesFile) {
    $Count = (Get-Content -Path $FixesFile -ErrorAction SilentlyContinue).Count
    $FixesBackup = Join-Path $BackupsDir "applied_fixes_archive_$Timestamp.jsonl"
    if ($DryRun) {
        Write-Host "[DRY RUN] Would archive $Count applied fixes -> $FixesBackup" -ForegroundColor Yellow
        Write-Host "[DRY RUN] Would reset $FixesFile to 0 lines" -ForegroundColor Yellow
    }
    else {
        Copy-Item -Path $FixesFile -Destination $FixesBackup -Force
        Clear-Content -Path $FixesFile -Force
        Write-Host "✅ [ARCHIVE] Archived $Count fixes to $FixesBackup and reset applied_fixes.jsonl" -ForegroundColor Green
    }
}

# 2b. Archive and reset validations.jsonl
if (Test-Path $ValidationsFile) {
    $ValCount = (Get-Content -Path $ValidationsFile -ErrorAction SilentlyContinue).Count
    $ValBackup = Join-Path $BackupsDir "validations_archive_$Timestamp.jsonl"
    if ($DryRun) {
        Write-Host "[DRY RUN] Would archive $ValCount validation records -> $ValBackup" -ForegroundColor Yellow
        Write-Host "[DRY RUN] Would reset $ValidationsFile to 0 lines" -ForegroundColor Yellow
    }
    else {
        Copy-Item -Path $ValidationsFile -Destination $ValBackup -Force
        Clear-Content -Path $ValidationsFile -Force
        Write-Host "✅ [ARCHIVE] Archived $ValCount validation records to $ValBackup and reset validations.jsonl" -ForegroundColor Green
    }
}

# 3. Reset memory.json according to -MemoryMode ("seeded" | "empty")
if ($MemoryMode -eq "empty") {
    if ($DryRun) {
        Write-Host "[DRY RUN] Would initialize empty memory ([]) -> $MemoryFile" -ForegroundColor Yellow
    }
    else {
        "[]" | Out-File -FilePath $MemoryFile -Encoding utf8
        Write-Host "✅ [RESET] Initialized empty memory (0 records) -> memory.json" -ForegroundColor Green
    }
}
elseif (Test-Path $BaselineMemory) {
    if ($DryRun) {
        Write-Host "[DRY RUN] Would copy $BaselineMemory -> $MemoryFile and run seed_verified_memory.py --output $MemoryFile" -ForegroundColor Yellow
    }
    else {
        Copy-Item -Path $BaselineMemory -Destination $MemoryFile -Force
        $SeedScript = Join-Path $RootDir "scripts\dev\seed_verified_memory.py"
        if (Test-Path $SeedScript) {
            python $SeedScript --output $MemoryFile
        }
        $SeedCount = (Get-Content -Path $MemoryFile | ConvertFrom-Json).Count
        Write-Host "✅ [RESTORE] Restored & seeded verified memory ($SeedCount records) -> memory.json" -ForegroundColor Green
    }
}
else {
    Write-Error "baseline_memory.json not found at $BaselineMemory"
}

# 4. Move generated report.md and escalation_summary.md files
$ReportsBackupDir = Join-Path $BackupsDir "reports_$Timestamp"
$GeneratedFiles = Get-ChildItem -Path $IncidentsDir -Recurse -File | Where-Object {
    $_.Name -eq "report.md" -or $_.Name -eq "escalation_summary.md"
}

if ($GeneratedFiles) {
    if ($DryRun) {
        Write-Host "[DRY RUN] Would move $($GeneratedFiles.Count) generated report files to $ReportsBackupDir" -ForegroundColor Yellow
        $GeneratedFiles | ForEach-Object { Write-Host "   - $($_.FullName)" -ForegroundColor Gray }
    }
    else {
        New-Item -ItemType Directory -Path $ReportsBackupDir -Force | Out-Null
        foreach ($file in $GeneratedFiles) {
            $scenarioName = $file.Directory.Name
            $targetDir = Join-Path $ReportsBackupDir $scenarioName
            New-Item -ItemType Directory -Path $targetDir -Force | Out-Null
            Move-Item -Path $file.FullName -Destination (Join-Path $targetDir $file.Name) -Force
            Write-Host "✅ [MOVED] Moved $($file.Directory.Name)/$($file.Name) -> $targetDir\$($file.Name)" -ForegroundColor Green
        }
    }
}
else {
    Write-Host "ℹ️  No generated report.md or escalation_summary.md files found in data/incidents/." -ForegroundColor Gray
}

# 5. Reset data/budget.sqlite3 (and WAL/SHM sidecars)
$BudgetDb = Join-Path $RootDir "data\budget.sqlite3"
foreach ($dbFile in @($BudgetDb, "$BudgetDb-wal", "$BudgetDb-shm")) {
    if (Test-Path $dbFile) {
        if ($DryRun) {
            Write-Host "[DRY RUN] Would remove $dbFile" -ForegroundColor Yellow
        }
        else {
            Remove-Item -Path $dbFile -Force
            Write-Host "[RESET] Removed budget state file: $dbFile" -ForegroundColor Green
        }
    }
}

Write-Host "`n[DONE] Demo state reset completed successfully." -ForegroundColor Cyan

