<#
.SYNOPSIS
  start_all.ps1 - Unified startup script for Incident Response Agent environment.
.DESCRIPTION
  1. Starts all three MCP servers (evidence on 8791, actions on 8792, intel on 8793).
  2. Verifies ports 8791, 8792, and 8793 are actively listening.
  3. Checks TrueForge agent runtime at http://127.0.0.1:8790.
     If not running, launches TrueForge with OUTBOUND_URL_ALLOWED_HOSTS='["127.0.0.1","localhost"]'.
  4. Waits for TrueForge health check.
  5. Displays an operational status summary.
  
  Options:
    -Stop: Gracefully terminates MCP servers and background TrueForge processes.
#>

[CmdletBinding()]
param(
    [switch]$Stop,
    [int]$TimeoutSeconds = 30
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
        if (-not [System.Environment]::GetEnvironmentVariable($k, "Process")) {
            [System.Environment]::SetEnvironmentVariable($k, $v, "Process")
        }
    }
}

if (-not $Stop) {
    $actionsToken = [System.Environment]::GetEnvironmentVariable("ACTIONS_MCP_TOKEN", "Process")
    $intelToken = [System.Environment]::GetEnvironmentVariable("INTEL_MCP_TOKEN", "Process")
    $placeholderActions = "your_actions_mcp_token_here"
    $placeholderIntel = "your_intel_mcp_token_here"

    if ([string]::IsNullOrWhiteSpace($actionsToken) -or $actionsToken -eq $placeholderActions -or
        [string]::IsNullOrWhiteSpace($intelToken) -or $intelToken -eq $placeholderIntel) {
        Write-Host "`n[SECURITY ERROR] Cannot start services:" -ForegroundColor Red
        Write-Host "  ACTIONS_MCP_TOKEN or INTEL_MCP_TOKEN is unset, empty, or still set to the placeholder in .env.example." -ForegroundColor Red
        Write-Host "  Please set genuine secret tokens in your .env file or environment before starting servers.`n" -ForegroundColor Yellow
        exit 1
    }
}

function Test-PortListening {
    param([int]$Port)
    try {
        $tcp = New-Object System.Net.Sockets.TcpClient
        $iar = $tcp.BeginConnect("127.0.0.1", $Port, $null, $null)
        $wait = $iar.AsyncWaitHandle.WaitOne(1000, $false)
        if ($wait -and $tcp.Connected) {
            $tcp.EndConnect($iar)
            $tcp.Close()
            return $true
        }
        $tcp.Close()
        return $false
    } catch {
        return $false
    }
}

if ($Stop) {
    Write-Host "[STOP] Stopping all services..." -ForegroundColor Yellow
    & (Join-Path $RootDir "start_mcp_servers.ps1") -Stop

    # Stop TrueForge node process if running
    Get-CimInstance Win32_Process | Where-Object {
        $_.Name -like "*node*" -and $_.CommandLine -match "trueforge"
    } | ForEach-Object {
        Write-Host "  Stopping TrueForge process $($_.ProcessId)" -ForegroundColor Gray
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
    }
    Write-Host "✅ [STOPPED] All MCP servers and TrueForge processes have been stopped." -ForegroundColor Green
    exit 0
}

Write-Host "====================================================================" -ForegroundColor Cyan
Write-Host "  Starting Incident Response Agent Environment (Cold Boot)" -ForegroundColor Cyan
Write-Host "====================================================================" -ForegroundColor Cyan

# 1. Start MCP Servers (Kill stale processes & launch clean daemons)
Write-Host "`n[1/3] Terminating any stale MCP processes and starting fresh daemons..." -ForegroundColor Yellow
$env:ENFORCE_VALIDATION = "1"
if (-not $env:VALIDATIONS_PATH) {
    $env:VALIDATIONS_PATH = Join-Path $RootDir "validations.jsonl"
}
if (-not $env:APPLIED_FIXES_PATH) {
    $env:APPLIED_FIXES_PATH = Join-Path $RootDir "applied_fixes.jsonl"
}
& (Join-Path $RootDir "start_mcp_servers.ps1")

# 2. Verify MCP Server Ports
Write-Host "`n[2/3] Verifying MCP server ports..." -ForegroundColor Yellow
$p8791 = Test-PortListening -Port 8791
$p8792 = Test-PortListening -Port 8792
$p8793 = Test-PortListening -Port 8793

if (-not $p8791) {
    Write-Warning "Port 8791 (incident-evidence) is not listening yet. Waiting 2 seconds..."
    Start-Sleep -Seconds 2
    $p8791 = Test-PortListening -Port 8791
}
if (-not $p8792) {
    Write-Warning "Port 8792 (incident-actions) is not listening yet. Waiting 2 seconds..."
    Start-Sleep -Seconds 2
    $p8792 = Test-PortListening -Port 8792
}
if (-not $p8793) {
    Write-Warning "Port 8793 (incident-intel) is not listening yet. Waiting 2 seconds..."
    Start-Sleep -Seconds 2
    $p8793 = Test-PortListening -Port 8793
}

Write-Host "  - Port 8791 (incident-evidence): $(if ($p8791) { 'ONLINE ✅' } else { 'OFFLINE ❌' })" -ForegroundColor $(if ($p8791) { 'Green' } else { 'Red' })
Write-Host "  - Port 8792 (incident-actions):  $(if ($p8792) { 'ONLINE ✅' } else { 'OFFLINE ❌' })" -ForegroundColor $(if ($p8792) { 'Green' } else { 'Red' })
Write-Host "  - Port 8793 (incident-intel):    $(if ($p8793) { 'ONLINE ✅' } else { 'OFFLINE ❌' })" -ForegroundColor $(if ($p8793) { 'Green' } else { 'Red' })

# 3. Check / Start TrueForge
Write-Host "`n[3/3] Checking TrueForge Agent Harness (http://127.0.0.1:8790)..." -ForegroundColor Yellow
$tfOnline = $false
try {
    $res = Invoke-RestMethod -Uri "http://127.0.0.1:8790/api/v1/agents" -Method Get -TimeoutSec 3 -ErrorAction SilentlyContinue
    if ($res) { $tfOnline = $true }
} catch {
    $tfOnline = $false
}

if ($tfOnline) {
    Write-Host "  TrueForge is already running and healthy at http://127.0.0.1:8790 ✅" -ForegroundColor Green
} else {
    Write-Host "  TrueForge is offline. Launching TrueForge with OUTBOUND_URL_ALLOWED_HOSTS..." -ForegroundColor Cyan
    $env:OUTBOUND_URL_ALLOWED_HOSTS = '["127.0.0.1","localhost"]'
    Start-Process -FilePath "npx" -ArgumentList "@truefoundry/trueforge" -NoNewWindow
    
    # Wait for health
    $elapsed = 0
    while ($elapsed -lt $TimeoutSeconds) {
        Start-Sleep -Seconds 2
        $elapsed += 2
        try {
            $check = Invoke-RestMethod -Uri "http://127.0.0.1:8790/api/v1/agents" -Method Get -TimeoutSec 2 -ErrorAction SilentlyContinue
            if ($check) {
                $tfOnline = $true
                break
            }
        } catch {}
    }
}

# 4. Status Summary
Write-Host "`n" + ("=" * 68) -ForegroundColor Cyan
Write-Host "  ENVIRONMENT STATUS SUMMARY" -ForegroundColor Cyan
Write-Host ("=" * 68) -ForegroundColor Cyan
Write-Host "  Evidence MCP Server: http://127.0.0.1:8791/sse $(if ($p8791) { ' [ONLINE]' } else { ' [OFFLINE]' })"
Write-Host "  Actions MCP Server:  http://127.0.0.1:8792/sse $(if ($p8792) { ' [ONLINE]' } else { ' [OFFLINE]' })"
Write-Host "  Intel MCP Server:    http://127.0.0.1:8793/sse $(if ($p8793) { ' [ONLINE]' } else { ' [OFFLINE]' })"
Write-Host "  TrueForge Runtime:   http://127.0.0.1:8790     $(if ($tfOnline) { ' [ONLINE]' } else { ' [OFFLINE]' })"
Write-Host ("=" * 68) -ForegroundColor Cyan

if ($p8791 -and $p8792 -and $p8793 -and $tfOnline) {
    Write-Host "`n🎉 All systems are operational and ready for incident response turns!" -ForegroundColor Green
} else {
    Write-Warning "`nOne or more services did not start cleanly. Review the logs above."
}
