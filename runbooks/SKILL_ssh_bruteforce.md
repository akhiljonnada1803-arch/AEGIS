# Runbook: SSH Authentication Failure Storm & Brute-Force Break-in Attempts

## Symptoms
- Massive surge in SSH authentication failure rate (`auth_failure_rate_per_sec`)
- Saturated SSH daemon connection slots (`active_ssh_sessions`)
- Repetitive log signatures: `POSSIBLE BREAK-IN ATTEMPT! reverse mapping checking getaddrinfo failed` and `Failed password for invalid user`
- SSH login attempts for legitimate users timing out or rejected due to connection exhaustion

## Likely Cause
A security policy update inadvertently disabled rate-limiting or firewall jails (e.g. fail2ban), allowing unthrottled brute-force password scanning and connection exhaustion on port 22.

## Evidence Checklist
- [ ] `deploys.json` shows recent `CFG-*` change affecting sshd/fail2ban/firewall rules
- [ ] `app.log` contains repetitive `POSSIBLE BREAK-IN ATTEMPT` and `Failed password for invalid user`
- [ ] `metrics.csv` confirms sharp elevation in `auth_failure_rate_per_sec` and `active_ssh_sessions`
- [ ] `onset_check.py` and `pattern_check.py` confirm causality and action compatibility

## Investigation Steps
1. Correlate alert timestamp with changes in `deploys.json`.
2. Inspect log signatures for attacker IPs and targeted usernames.
3. Validate temporal causality between firewall config change and authentication failure onset.
4. Execute `pattern_check.py` with proposed action `revert_config`.

## Fix Options (in priority order)
1. `revert_config` — Revert configuration change (`CFG-302`) to reinstate fail2ban and rate-limiting jails.
   - **Blast radius:** Dropped connections for hostile sources; legitimate sessions unaffected.
2. `restart_service` — Rolling restart of SSH daemon (temporary relief to flush stale connections).

## Undo Plan
- Re-apply modified security configurations only after adding strict IP allowlists or alternative ports.
