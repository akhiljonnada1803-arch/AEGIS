# Runbook: Bad Code Deploy

## Symptoms
- Sudden 5xx error rate spike immediately following a code deployment
- `NullPointerException` (NPE) or similar unhandled exceptions dominating `app.log`
- Latency (`latency_p99_ms`) sharply elevated — often 10–20× normal
- Alert triggered within minutes of a `DEPLOY-*` event in `deploys.json`

## Likely Cause
A defective code change introduced a runtime exception (e.g. NPE in a code path
exercised under live traffic). The deploy is the proximate cause.

## Evidence Checklist
- [ ] `deploys.json` contains a `DEPLOY-*` event within 5–10 min before the alert
- [ ] `onset_check.py` returns `passes: true` (deploy → error within window)
- [ ] `pattern_check.py` returns `passes: true` for `rollback_deploy`
- [ ] `app.log` shows `NullPointerException` or matching stack-trace errors spiking post-deploy
- [ ] 5xx rate jumped from baseline (< 1%) to ≥ 10% at or after the deploy timestamp

## Investigation Steps
1. Check `deploys.json` for the most recent `DEPLOY-*` event prior to `alert.triggered_at`.
2. Run `onset_check.py --error-onset <alert.triggered_at> --change-time <deploy.timestamp>`.
3. Grep `app.log` for `NullPointerException` — confirm the exception class and affected method.
4. Confirm `latency_p99_ms` spiked in `metrics.csv` coinciding with the deploy time.
5. Check whether the error is isolated to one endpoint/class or cross-cutting.
6. Run `pattern_check.py --dominant-error "NullPointerException" --proposed-action rollback_deploy`.

## Fix Options (in priority order)
1. `rollback_deploy` — Roll back `checkout-api` to the last known-good image/tag.
   - **Blast radius:** 2–3 minutes of mixed traffic during the rolling rollback; error rate
     will drop within one pod rollover cycle.
   - **ETA to recovery:** ~3 minutes (Kubernetes rolling update at default speed).
   - **Pre-condition:** Confirm previous image tag is available in the container registry.
2. `restart_service` — Hard restart as a temporary stabiliser if rollback infra is unavailable.
   - **Blast radius:** ~30 s of downtime; NPE may recur after restart if code is still bad.
   - **Use only as a bridge** while rollback is being prepared.

## Undo Plan
- For `rollback_deploy`: Re-deploy the fixed version after root-cause analysis and
  code fix are complete. Requires a new deploy ticket and QA sign-off.
- For `restart_service`: No undo — service returns to its current (broken) code,
  so this is a temporary measure only.

## Post-Incident Actions
- File a bug for the NPE with the stack trace from `app.log`.
- Add a regression test covering the affected code path (`CartService.applyDiscount()`).
- Review deploy pipeline for pre-prod staging coverage of the affected endpoint.

## Related Runbooks
- `SKILL_db_conn_leak.md` — if connection errors also appear (cascading effect)
- `SKILL_memory_leak.md` — if OOM errors emerge post-deploy (possible memory regression)
