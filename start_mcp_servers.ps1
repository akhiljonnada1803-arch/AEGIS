<#
.SYNOPSIS
  start_mcp_servers.ps1 - Starts the Incident Response MCP Servers for TrueForge.
.DESCRIPTION
  Launches:
    - evidence_mcp_server.py via SSE transport on 127.0.0.1:8791
    - apply_fix_server.py via SSE transport on 127.0.0.1:8792
    - incident_intel_server.py via SSE transport on 127.0.0.1:8793
#>

[CmdletBinding()]
param(
    [switch]$Stop,
    [switch]$Status
)

$RootDir = $PSScriptRoot
if (-not $RootDir) {
    $RootDir = Get-Location
}

# Load .env if present
$EnvFile = Join-Path $RootDir ".env"
if (Test-Path $EnvFile) {
    Get-Content $EnvFile | Where-Object { $_ -match '^\s*([^#=]+)\s*=\s*(.*)\s*$' } | ForEach-Object {
        $k = $matches[1].Trim()
        $v = $matches[2].Trim()
        if ($k -notin @("AEGIS_OPERATOR_USERNAME", "AEGIS_OPERATOR_PASSWORD", "AEGIS_AUTH_DB_PATH", "AEGIS_CORS_ORIGINS", "AEGIS_PUBLIC_URL") -and
            -not [System.Environment]::GetEnvironmentVariable($k, "Process")) {
            [System.Environment]::SetEnvironmentVariable($k, $v, "Process")
        }
    }
}
# Operator login credentials belong only in the gateway process, never MCP/TrueForge children.
Remove-Item Env:AEGIS_OPERATOR_USERNAME, Env:AEGIS_OPERATOR_PASSWORD, Env:AEGIS_AUTH_DB_PATH -ErrorAction SilentlyContinue


if (-not $Stop -and -not $Status) {
    $evidenceToken = [System.Environment]::GetEnvironmentVariable("EVIDENCE_MCP_TOKEN", "Process")
    $actionsToken = [System.Environment]::GetEnvironmentVariable("ACTIONS_MCP_TOKEN", "Process")
    $intelToken = [System.Environment]::GetEnvironmentVariable("INTEL_MCP_TOKEN", "Process")
    $placeholderEvidence = "your_evidence_mcp_token_here"
    $placeholderActions = "your_actions_mcp_token_here"
    $placeholderIntel = "your_intel_mcp_token_here"

    if ([string]::IsNullOrWhiteSpace($evidenceToken) -or $evidenceToken -eq $placeholderEvidence -or
        [string]::IsNullOrWhiteSpace($actionsToken) -or $actionsToken -eq $placeholderActions -or
        [string]::IsNullOrWhiteSpace($intelToken) -or $intelToken -eq $placeholderIntel) {
        Write-Host "`n[SECURITY ERROR] Cannot start MCP servers:" -ForegroundColor Red
        Write-Host "  EVIDENCE_MCP_TOKEN, ACTIONS_MCP_TOKEN, or INTEL_MCP_TOKEN is unset, empty, or still set to the placeholder in .env.example." -ForegroundColor Red
        Write-Host "  Please set genuine secret tokens in your .env file or environment before starting servers.`n" -ForegroundColor Yellow
        exit 1
    }
}

$EvidenceScript = Join-Path $RootDir "evidence_mcp_server.py"
$ActionsScript = Join-Path $RootDir "apply_fix_server.py"
$IntelScript = Join-Path $RootDir "incident_intel_server.py"

function Stop-ExistingServers {
    Write-Host "[STOP] Stopping existing MCP server processes..." -ForegroundColor Yellow
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -like "*python*" -and ($_.CommandLine -match "evidence_mcp_server\.py" -or $_.CommandLine -match "apply_fix_server\.py" -or $_.CommandLine -match "incident_intel_server\.py")
    } | ForEach-Object {
        Write-Host "  Stopping Windows PID $($_.ProcessId): $($_.Name)" -ForegroundColor Gray
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }

    # Also clean up any WSL background instances and ports if WSL is available
    try {
        wsl bash -c "pkill -9 -f 'evidence_mcp_server.py|apply_fix_server.py|incident_intel_server.py' 2>/dev/null || true; fuser -k -9 8791/tcp 8792/tcp 8793/tcp 2>/dev/null || true" | Out-Null
    } catch {}
}

if ($Stop) {
    Stop-ExistingServers
    Write-Host "[DONE] All MCP servers stopped." -ForegroundColor Green
    exit 0
}

if ($Status) {
    Write-Host "[STATUS] Checking MCP Server processes..." -ForegroundColor Cyan
    $procs = Get-CimInstance Win32_Process | Where-Object {
        $_.Name -like "*python*" -and ($_.CommandLine -match "evidence_mcp_server\.py" -or $_.CommandLine -match "apply_fix_server\.py" -or $_.CommandLine -match "incident_intel_server\.py")
    }
    if ($procs) {
        $procs | Select-Object ProcessId, CommandLine | Format-Table -AutoSize
    }
    $wsl = wsl bash -c "ps -ef | grep -E 'evidence_mcp_server|apply_fix_server|incident_intel_server' | grep -v grep"
    if ($wsl) {
        Write-Host "WSL Background Processes:" -ForegroundColor Cyan
        Write-Host $wsl
    }
    if (-not $procs -and -not $wsl) {
        Write-Host "No active MCP servers found." -ForegroundColor DarkYellow
    }
    exit 0
}

Stop-ExistingServers

Write-Host "[START] Launching Incident Evidence Server (SSE on 127.0.0.1:8791)..." -ForegroundColor Cyan
Write-Host "[START] Launching Incident Actions Server (SSE on 127.0.0.1:8792)..." -ForegroundColor Cyan
Write-Host "[START] Launching Incident Intel Server (SSE on 127.0.0.1:8793)..." -ForegroundColor Cyan

$env:ENFORCE_VALIDATION = "1"
$env:ENFORCE_APPROVAL = "1"
$env:PRODUCTION_MODE = "1"
python -c "from security.key_manager import validate_production_encryption_preflight; validate_production_encryption_preflight()"
if ($LASTEXITCODE -ne 0) {
    Write-Host "`n[SECURITY ERROR] Production encryption preflight failed. Set a valid 32-byte base64 AEGIS_DATA_ENCRYPTION_KEY in .env or environment." -ForegroundColor Red
    exit 1
}
if (-not $env:VALIDATIONS_PATH) {
    $env:VALIDATIONS_PATH = Join-Path $RootDir "validations.jsonl"
}
if (-not $env:APPLIED_FIXES_PATH) {
    $env:APPLIED_FIXES_PATH = Join-Path $RootDir "applied_fixes.jsonl"
}

$LogsDir = Join-Path $RootDir "logs"
if (-not (Test-Path $LogsDir)) {
    New-Item -ItemType Directory -Path $LogsDir -Force | Out-Null
}

$savedEvidence = $env:EVIDENCE_MCP_TOKEN
$savedActions = $env:ACTIONS_MCP_TOKEN
$savedIntel = $env:INTEL_MCP_TOKEN
$savedApproval = $env:APPROVAL_SIGNING_SECRET
$savedEncKey = $env:AEGIS_DATA_ENCRYPTION_KEY

# Launch each MCP server with only the credentials it actually requires
Remove-Item Env:ACTIONS_MCP_TOKEN, Env:INTEL_MCP_TOKEN, Env:APPROVAL_SIGNING_SECRET, Env:AEGIS_DATA_ENCRYPTION_KEY -ErrorAction SilentlyContinue
$env:EVIDENCE_MCP_TOKEN = $savedEvidence
Start-Process -FilePath "python" -ArgumentList @("evidence_mcp_server.py", "sse", "8791") -WorkingDirectory $RootDir -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogsDir "evidence_mcp.out.log") -RedirectStandardError (Join-Path $LogsDir "evidence_mcp.err.log")

Remove-Item Env:EVIDENCE_MCP_TOKEN, Env:INTEL_MCP_TOKEN -ErrorAction SilentlyContinue
$env:ACTIONS_MCP_TOKEN = $savedActions
$env:APPROVAL_SIGNING_SECRET = $savedApproval
if ($savedEncKey) { $env:AEGIS_DATA_ENCRYPTION_KEY = $savedEncKey }
Start-Process -FilePath "python" -ArgumentList @("apply_fix_server.py", "sse", "8792") -WorkingDirectory $RootDir -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogsDir "actions_mcp.out.log") -RedirectStandardError (Join-Path $LogsDir "actions_mcp.err.log")

Remove-Item Env:EVIDENCE_MCP_TOKEN, Env:ACTIONS_MCP_TOKEN, Env:APPROVAL_SIGNING_SECRET -ErrorAction SilentlyContinue
$env:INTEL_MCP_TOKEN = $savedIntel
if ($savedEncKey) { $env:AEGIS_DATA_ENCRYPTION_KEY = $savedEncKey }
Start-Process -FilePath "python" -ArgumentList @("incident_intel_server.py", "sse", "8793") -WorkingDirectory $RootDir -WindowStyle Hidden -RedirectStandardOutput (Join-Path $LogsDir "intel_mcp.out.log") -RedirectStandardError (Join-Path $LogsDir "intel_mcp.err.log")

$env:EVIDENCE_MCP_TOKEN = $savedEvidence
$env:ACTIONS_MCP_TOKEN = $savedActions
$env:INTEL_MCP_TOKEN = $savedIntel
$env:APPROVAL_SIGNING_SECRET = $savedApproval
if ($savedEncKey) { $env:AEGIS_DATA_ENCRYPTION_KEY = $savedEncKey }

Start-Sleep -Seconds 3

$procs = Get-CimInstance Win32_Process | Where-Object {
    $_.Name -like "*python*" -and ($_.CommandLine -match "evidence_mcp_server\.py" -or $_.CommandLine -match "apply_fix_server\.py" -or $_.CommandLine -match "incident_intel_server\.py")
}

if ($procs -and ($procs | Measure-Object).Count -ge 3) {
    Write-Host "`n[OK] MCP Servers started successfully!" -ForegroundColor Green
    Write-Host "  - evidence_mcp_server   on http://127.0.0.1:8791/sse"
    Write-Host "  - apply_fix_server      on http://127.0.0.1:8792/sse"
    Write-Host "  - incident_intel_server on http://127.0.0.1:8793/sse"
    $procs | Select-Object ProcessId, CommandLine | Format-Table -AutoSize
} else {
    Write-Error "Failed to start one or more MCP servers. Check logs/ for details."
}
