# Worker / Concurrency Model

Two independent levels (do not confuse):

1. **Kimina server REPL pool** (`LEAN_SERVER_MAX_REPLS`): actual parallel Lean REPL processes. This is the real concurrency/caching boundary.
2. **Wrapper dispatch** (`--batch-size`): how many snippets the wrapper sends per `/api/check` request. The wrapper currently sends batches sequentially (one request at a time) and relies on Kimina to run snippets (Kimina uses async gather internally).

## Recommended pairing
- Set `LEAN_SERVER_MAX_REPLS` to available CPU/memory budget (e.g. 2-8).
- Use wrapper `--batch-size` >= REPLs for throughput (e.g. 8-32) but keep reasonable for timeout budgeting.
- For small/local runs: `MAX_REPLS=1-2`, `--batch-size 1-4`.

## Timeout semantics
- `--timeout` is passed to Kimina as per-snippet timeout (seconds). Kimina enforces it (`asyncio.wait_for`) and returns `error="Lean REPL command timed out in ..."`.
- The wrapper HTTP client uses `max(timeout*len(snippets), timeout+30)` as transport timeout to avoid the wrapper firing before Kimina reports the snippet timeout.
- `--global-wall-secs` is wrapper-side dispatch budget (coarse). It stops dispatching new batches once spent >= budget and marks remaining `budget_exceeded`. An in-flight batch may finish.

## Observed test
- Server REPLs=2, wrapper batch-size 8, 20 candidates: all completed (ok), no hang.
- Server REPLs=8 / wrapper small batch: underutilized but correct (not run at scale here; config relationship documented).
- Server killed mid-batch: wrapper exits cleanly, rows marked `infra_error` with `likely_cause=server_unreachable` (no hang, no reconnect).
