# Runbook: Database Connection Leak

## Symptoms
- Error: "connection pool exhausted" or "HikariPool" timeout
- DB connections at max, CPU normal, traffic normal
- `db_connections_active` metric pinned at the configured pool maximum
- Downstream services reporting cascading timeouts (e.g. payments-service)

## Likely Cause
A recent configuration change reduced `db.pool.max_connections` below the
traffic-required baseline, causing all connections to be exhausted under
normal load.

## Evidence Checklist
- [ ] `deploys.json` contains a recent `CFG-*` change to `db.pool.max_connections`
- [ ] `onset_check.py` returns `passes: true` (change → error within 5 min)
- [ ] `pattern_check.py` returns `passes: true` for `revert_config` or `restart_service`
- [ ] `cpu_pct` and `request_rate_rpm` are within normal range (rules out traffic spike)

## Investigation Steps
1. Check `deploys.json` for recent config changes to `db.pool.max_connections`.
2. Run `onset_check.py --error-onset <alert.triggered_at> --change-time <cfg.timestamp>`.
3. Verify `cpu_pct` ≤ 60% and `request_rate_rpm` within ±20% of baseline in `metrics.csv`.
4. Confirm `db_connections_active` is pegged at the new (lower) pool maximum.
5. Grep `app.log` for `HikariPool` / `connection pool exhausted` to quantify error volume.

## Fix Options (in priority order)
1. `revert_config` — Revert `db.pool.max_connections` to its previous value (e.g. 50).
   - **Blast radius:** Brief reconnect storm (~5 s) as idle connections are re-established.
   - **ETA to recovery:** ~60 seconds after config is applied.
2. `restart_service` — Restart `registration-api` to clear stuck connection handles.
   - **Blast radius:** ~30 s of downtime for in-flight requests; clients will see 503.
   - **ETA to recovery:** ~90 seconds (service boot + pool warm-up).

## Undo Plan
- For `revert_config`: Re-apply the reduced pool size configuration (requires a separate
  change-management ticket and approval, as the original reduction may have been intentional
  capacity planning).
- For `restart_service`: No undo needed; service returns to normal operation.

## Related Runbooks
- `SKILL_bad_deploy.md` — if logs also show NullPointerException (ruling out config-only cause)
- `SKILL_memory_leak.md` — if OOM errors accompany the pool exhaustion
