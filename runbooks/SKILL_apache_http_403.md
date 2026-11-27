# Runbook: Apache HTTP 403 Forbidden Spike

## Symptoms
- Sudden spike in HTTP 403 Forbidden response rate on Apache web server
- `Directory index forbidden by rule: /var/www/html/` dominating `app.log`
- Alert triggered within minutes of a configuration change `CFG-*`
- Endpoints return access denied to public clients attempting to load index or directory root

## Likely Cause
A configuration change modified `httpd.conf` access controls (such as `Options -Indexes` or `DirectoryIndex` disabled), inadvertently blocking legitimate client access.

## Evidence Checklist
- [ ] `deploys.json` shows a `CFG-*` config change applied within 10 minutes prior to error onset
- [ ] `onset_check.py` returns `passes: true`
- [ ] `pattern_check.py` returns `passes: true` for `revert_config`
- [ ] `app.log` shows repetitive `Directory index forbidden by rule` errors
- [ ] `metrics.csv` confirms `http_403_rate_pct` spike coinciding with the config change

## Investigation Steps
1. Review `deploys.json` for recent `CFG-*` entries targeting `apache-service`.
2. Inspect `app.log` for access denial messages and affected paths (`/var/www/html/`).
3. Verify temporal causality between config deployment and error threshold crossing.
4. Validate remediation proposal with `pattern_check.py`.

## Fix Options (in priority order)
1. `revert_config` — Revert configuration change (`CFG-301`) to restore prior `httpd.conf` settings.
   - **Blast radius:** Transient connection reset during config reload (~2-5s).
   - **Preconditions:** Previous stable configuration exists in version control.
2. `restart_service` — Graceful reload of Apache service (only effective if config file was restored on disk).

## Undo Plan
- Re-apply hardened configuration after updating index files or directory exemptions.
