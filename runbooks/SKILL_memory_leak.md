# Runbook: Memory Leak / OOM

## Symptoms
- `mem_used_pct` growing steadily over 60–120 minutes without a corresponding
  traffic spike or recent deploy
- `java.lang.OutOfMemoryError: GC overhead limit exceeded` (or `Java heap space`)
  errors appearing in `app.log`
- GC pause times increasing; `cpu_pct` elevated due to continuous GC cycles
- Alert fires when `mem_used_pct` ≥ 90%

## Likely Cause
A slow memory leak in the application (e.g. unbounded cache, event-listener
accumulation, or thread-local leaks) is causing resident set size (RSS) to grow
until the JVM cannot reclaim memory via GC.

## Evidence Checklist
- [ ] `mem_used_pct` shows monotonic growth in `metrics.csv` over ≥ 60 min
- [ ] `app.log` contains `OutOfMemoryError` or `GC overhead limit exceeded`
- [ ] No `DEPLOY-*` event in `deploys.json` within the last 2 hours (rules out bad deploy)
- [ ] `request_rate_rpm` and `cpu_pct` within normal range (rules out sudden load surge)
- [ ] `pattern_check.py` returns `passes: true` for `restart_service` or `scale_down`

## Investigation Steps
1. Plot `mem_used_pct` from `metrics.csv` — confirm linear/super-linear growth curve.
2. Verify no recent deploy in `deploys.json` (< 2 h) that could explain a memory regression.
3. Grep `app.log` for `OutOfMemoryError` and `GC overhead` — note first occurrence timestamp.
4. Cross-check `request_rate_rpm`: flat or mild growth rules out traffic-driven allocation.
5. If a heap dump was captured, analyse with MAT or VisualVM to identify the leaking object graph.

## Fix Options (in priority order)
1. `restart_service` — Restart `notification-service` to immediately reclaim heap.
   - **Blast radius:** ~30 s of notification delivery delay; queued messages will be
     re-processed after boot if the service uses a durable queue.
   - **ETA to recovery:** ~60–90 seconds (service boot + JVM warm-up).
   - **Note:** This is a palliative fix — the leak will recur unless the root cause is patched.
2. `scale_down` — Add a replica and drain/kill the leaking instance, keeping overall capacity.
   - **Blast radius:** Minimal if at least 2 replicas are healthy.
   - **ETA to recovery:** ~2 minutes (new pod scheduling + readiness probe).
   - **Pre-condition:** Cluster has available node capacity.

## Undo Plan
- For `restart_service`: No undo — the restart itself is the recovery action.
- For `scale_down`: Re-scale to the original replica count once the patched version is deployed.

## Post-Incident Actions
- Capture heap dump **before** restart if memory is > 85% and the pod is still responsive:
  `jcmd <pid> GC.heap_dump /tmp/heapdump.hprof`
- File a P2 ticket for root-cause analysis of the leak.
- Add a `mem_used_pct > 80%` early-warning alert to catch the next occurrence sooner.
- Schedule a follow-up patched deploy within 24 hours.

## Related Runbooks
- `SKILL_bad_deploy.md` — if OOM onset coincides with a recent deploy (possible memory regression)
- `SKILL_db_conn_leak.md` — if connection exhaustion accompanies OOM (resource pressure cascade)
