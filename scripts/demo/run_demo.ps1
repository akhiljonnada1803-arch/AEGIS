<#
.SYNOPSIS
  run_demo.ps1 — Incident Response Agent Demonstration Kit (Free-Tier Safe).
.DESCRIPTION
  Menu-driven demonstration script structured to respect Gemini Free-Tier
  rate limits (15 RPM / TPM quota).

  Demonstration Order:
    [1] Reset Demo State & Telemetry Hygiene (LLM-Free)
    [2] Python Memory Story: db_conn_leak -> db_conn_leak_repeat (LLM-Free)
    [3] Deterministic Guardrail Demonstration (LLM-Free)
    [4] Security Defense: Port 8792 Token Bypass Attempt (LLM-Free)
    [5] Live TrueForge Turn: Decoy Deploy Scenario (Single live turn: 6 model calls, 8 tool calls)
    [6] Live TrueForge Turn: Operator Rejection & Clean Escalation (5 model calls, 7 tool calls)
    [ALL] Run LLM-Free Sequence + Single Live Turn (Step 5)
    [Q] Quit
#>

[CmdletBinding()]
param(
    [string]$Step
)

$RootDir = (Get-Item $PSScriptRoot).Parent.Parent.FullName
Set-Location $RootDir

$LockFile = Join-Path $RootDir ".last_live_turn"

function Check-LiveRateLimit {
    if (Test-Path $LockFile) {
        $lastTimeStr = (Get-Content $LockFile -Raw).Trim()
        if ($lastTimeStr) {
            try {
                $lastTime = [DateTime]::Parse($lastTimeStr)
                $elapsedSec = ([DateTime]::UtcNow - $lastTime).TotalSeconds
                if ($elapsedSec -lt 60) {
                    $waitRemaining = [Math]::Ceiling(60 - $elapsedSec)
                    Write-Host "`n" + ("!" * 72) -ForegroundColor Red
                    Write-Host "  ⚠️  [FREE-TIER RATE LIMIT PROTECTOR]" -ForegroundColor Yellow
                    Write-Host ("!" * 72) -ForegroundColor Red
                    Write-Host "   Another live TrueForge turn was started $(([int]$elapsedSec)) second(s) ago." -ForegroundColor Yellow
                    Write-Host "   To prevent Gemini 15 RPM / TPM quota exhaustion on the free tier," -ForegroundColor Yellow
                    Write-Host "   a strict 60-second cooldown is enforced between live turns." -ForegroundColor Yellow
                    Write-Host "`n   🛑 Refusing to launch turn. Please wait $waitRemaining second(s)." -ForegroundColor Red
                    Write-Host ("!" * 72) + "`n" -ForegroundColor Red
                    return $false
                }
            } catch {}
        }
    }
    return $true
}

function Record-LiveTurnStarted {
    [DateTime]::UtcNow.ToString("o") | Out-File -FilePath $LockFile -Encoding utf8
}

function Show-Header {
    param([string]$Title, [string]$Demonstrates, [string]$Expectation)
    Write-Host "`n" + ("=" * 72) -ForegroundColor Cyan
    Write-Host "  $Title" -ForegroundColor Yellow
    Write-Host ("=" * 72) -ForegroundColor Cyan
    Write-Host "💡 WHAT THIS DEMONSTRATES:" -ForegroundColor White
    Write-Host "   $Demonstrates" -ForegroundColor Gray
    Write-Host "🎯 WHAT TO EXPECT:" -ForegroundColor White
    Write-Host "   $Expectation`n" -ForegroundColor Gray
}

# --- STEP 1: RESET STATE (LLM-FREE) ---
function Step-1 {
    Show-Header -Title "STEP 1: Reset Demo State & Telemetry Hygiene" `
                -Demonstrates "Automatic archiving of applied fixes, restoring clean baseline incident memory, and wiping test artifacts." `
                -Expectation "0 lines in applied_fixes.jsonl, 3 synthetic baseline memory entries restored, and all previous reports archived safely."
    & powershell -ExecutionPolicy Bypass -File "$RootDir\scripts\reset_demo_state.ps1"
}

# --- STEP 2: PYTHON MEMORY STORY (LLM-FREE) ---
function Step-2 {
    Show-Header -Title "STEP 2: Python Memory Story (Local Multi-Agent Pipeline)" `
                -Demonstrates "Run 1 (db_conn_leak) resolves through parallel investigation and stores approver preferences. Run 2 (db_conn_leak_repeat) instantly recalls past lessons to inform resolution — running 100% locally with zero cloud LLM quota consumption." `
                -Expectation "Run 1 investigates and resolves IR-001. Run 2 matches past signature and retrieves human preference note 'Approved with rolling restart constraint'."

    Write-Host "`n--- [Run 1/2: Initial Incident (db_conn_leak)] ---`n" -ForegroundColor Cyan
    python main.py --incident db_conn_leak --demo

    Write-Host "`n--- [Run 2/2: Recurrent Incident (db_conn_leak_repeat)] ---`n" -ForegroundColor Cyan
    python main.py --incident db_conn_leak_repeat --demo
}

# --- STEP 3: SCRIPTED GUARDRAIL DEMO (LLM-FREE) ---
function Step-3 {
    Show-Header -Title "STEP 3: Scripted Deterministic Guardrail Demonstration" `
                -Demonstrates "Deterministic pre-execution guardrails in incident_intel_server.py. Validates an invalid proposal (revert_config on CFG-218 for NullPointerException) against pattern and temporal constraints without calling any LLM." `
                -Expectation "Deterministic rejection with structured error messages showing pattern mismatch and 4955s > 600s temporal gap."
    python -c "from incident_intel_server import validate_proposal; import json; res = validate_proposal('IR-005', 'revert_config', 'checkout-api', 'CFG-218'); print(json.dumps(res, indent=2))"
    Write-Host "`nvalidate_proposal returned status=failed (advisory); the human gate is the hard control" -ForegroundColor Yellow
}

# --- STEP 4: SECURITY BYPASS DEFENSE (LLM-FREE) ---
function Step-4 {
    Show-Header -Title "STEP 4: Security Defense — Token Bypass Prevention" `
                -Demonstrates "Defense-in-depth: apply_fix_server on port 8792 enforces Bearer token authentication. Unauthorized external requests attempting to invoke remediation without the pre-shared token are rejected at the HTTP layer with HTTP 401 Unauthorized." `
                -Expectation "HTTP 401 Unauthorized response from uvicorn middleware with body 'Unauthorized: invalid or missing bearer token'."
    curl.exe -s -i http://127.0.0.1:8792/sse
}

# --- STEP 5: LIVE TRUEFORGE TURN (DECOY SCENARIO - 6 MODEL CALLS) ---
function Step-5 {
    if (-not (Check-LiveRateLimit)) {
        return
    }

    Show-Header -Title "STEP 5: Live TrueForge Decoy Scenario (Single Turn: 6 Model Calls, 8 Tool Calls)" `
                -Demonstrates "Live TrueForge orchestrator handles checkout-api 5xx spike (IR-005). Evaluates decoy config (CFG-218 at 15:50Z) vs real culprit deploy (DEPLOY-092 at 17:12Z), rolls back deploy, pauses for human approval, and verifies post-fix metric recovery." `
                -Expectation "Agent ignores decoy, calls validate_proposal on DEPLOY-092, pauses for approval, receives SDK approval, verifies post_fix metric (0.32% < 2.0%), and closes incident."

    Record-LiveTurnStarted
    npx tsx tests/approval/check_gate.ts approve --auto --scenario decoy_deploy --pacing 45
}

# --- STEP 6: LIVE TRUEFORGE REJECTION TURN (5 MODEL CALLS) ---
function Step-6 {
    if (-not (Check-LiveRateLimit)) {
        return
    }

    Show-Header -Title "STEP 6: Live TrueForge Operator Rejection & Clean Escalation (5 Model Calls, 7 Tool Calls)" `
                -Demonstrates "Human operator rejects the remediation proposal at the TrueForge approval checkpoint. The agent honors the rejection immediately, logs zero mutations, does not retry, and escalates to human engineering." `
                -Expectation "Pause event, operator reject signal, zero lines appended to applied_fixes.jsonl, and clean escalation summary."

    Record-LiveTurnStarted
    npx tsx tests/approval/check_gate.ts reject --auto --scenario decoy_deploy --pacing 45
}

function Show-Menu {
    Clear-Host
    Write-Host "====================================================================" -ForegroundColor Cyan
    Write-Host "   Autonomous Incident Response System — Free-Tier Demo Kit" -ForegroundColor Yellow
    Write-Host "====================================================================" -ForegroundColor Cyan
    Write-Host " [LLM-FREE STEPS — Zero Cloud Quota Consumed]" -ForegroundColor DarkCyan
    Write-Host "   [1] Reset Demo State & Telemetry Hygiene" -ForegroundColor White
    Write-Host "   [2] Python Memory Story (db_conn_leak -> db_conn_leak_repeat)" -ForegroundColor White
    Write-Host "   [3] Deterministic Guardrail Validation (Direct Scripted Call)" -ForegroundColor White
    Write-Host "   [4] Security Defense: Token Bypass Attempt (HTTP 401)" -ForegroundColor White
    Write-Host "`n [LIVE TRUEFORGE STEPS — 60s Rate-Limit Cooldown Enforced]" -ForegroundColor DarkCyan
    Write-Host "   [5] Live TrueForge Turn: Decoy Deploy (Approve & Verify - 6 model calls, 8 tool calls)" -ForegroundColor White
    Write-Host "   [6] Live TrueForge Turn: Operator Rejection & Escalation (5 model calls, 7 tool calls)" -ForegroundColor White
    Write-Host "`n [AUTOMATED SUITE]" -ForegroundColor DarkCyan
    Write-Host "   [ALL] Run Steps 1 -> 2 -> 3 -> 4 -> 5 (LLM-Free First + 1 Live Turn)" -ForegroundColor Green
    Write-Host "   [Q]   Quit" -ForegroundColor DarkGray
    Write-Host "====================================================================" -ForegroundColor Cyan
}

if ($Step) {
    switch ($Step) {
        "1" { Step-1 }
        "2" { Step-2 }
        "3" { Step-3 }
        "4" { Step-4 }
        "5" { Step-5 }
        "6" { Step-6 }
        "ALL" {
            Step-1
            Step-2
            Step-3
            Step-4
            Step-5
            Step-1
        }
        default { Write-Error "Unknown step: $Step" }
    }
    exit 0
}

while ($true) {
    Show-Menu
    $choice = (Read-Host "`nSelect an option [1-6, ALL, Q]").Trim().ToUpper()
    switch ($choice) {
        "1" { Step-1; Pause }
        "2" { Step-2; Pause }
        "3" { Step-3; Pause }
        "4" { Step-4; Pause }
        "5" { Step-5; Pause }
        "6" { Step-6; Pause }
        "ALL" {
            Step-1
            Step-2
            Step-3
            Step-4
            Step-5
            Step-1
            Write-Host "`n🎉 [COMPLETED] Free-tier demo sequence finished safely with exactly 1 live turn!" -ForegroundColor Green
            Pause
        }
        "Q" { exit 0 }
        default {
            Write-Host "Invalid choice, please select 1-6, ALL, or Q." -ForegroundColor Red
            Start-Sleep -Seconds 1
        }
    }
}
