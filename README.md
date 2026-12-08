# kimina-batchcheck — v0.9.1

Production-ready wrapper for trusted AI generators; see LIMITATIONS.md.

Thin wrapper over Kimina Lean Server (Lean 4 / REPL).

Thin wrapper over [Kimina Lean Server](https://github.com/Project-Numina/kimina-lean-server) for AI-generated Lean 4 proof checking.

**What it is:** a small normalization/control layer (status contract, budget-as-status, early abort, priority, JSONL) over Kimina's REPL pool.  
**What it is not:** not a standalone verifier, not a Kimina/ProofGym replacement, not worktree isolation, not sandboxed, not "production-grade".

## Why
- Kimina already provides the hard parts (parallel REPL pool, header/import reuse, batch API, per-snippet timing).
- Missing for AI loops: stable typed status contract (incl. `sorry` as non-ok), global wall budget, early abort, priority, JSONL, and actionability on REPL crashes.

## Quickstart

```bash
# 1) bootstrap (clean Linux box; no Docker, no Mathlib required for smoke)
./setup.sh

# 2) start Kimina server (see setup.sh output for env vars), then:
python kimina_batch.py --base http://127.0.0.1:8000 \
  --input test/smoke_corpus.jsonl --out /tmp/out.jsonl \
  --timeout 30 --batch-size 4 --order fifo
```

Input JSONL: `{"id":"t1","code":"theorem t : True := by trivial","path":"t.lean","priority":0}`
Output JSONL: one record per candidate (see `STATUS_CONTRACT.md`).

## Controls
- `--global-wall-secs N` — stop dispatch when spent >= N; remaining rows become `budget_exceeded` (counted, no missing rows)
- `--early-abort` — stop after first non-`ok`; remaining become `aborted`
- `--order fifo|priority` — `priority` sorts by descending `priority`
- `--reject-eval` — **best-effort heuristic** (off by default) rejects `#eval/#run/native_decide/unsafe/IO.Process`; not a sandbox

## Real probe evidence (this machine)
- Mathlib-backed Kimina probe: `ok/sorry/elab_error` exercised; `timeout` exercised (`#eval IO.sleep` with 2s timeout -> Kimina `Lean REPL command timed out in 2.0 seconds`).
- `sorry` confirmed non-ok (warning + `sorries[]`, no top-level error).
- OOM (512M RLIMIT_AS, large alloc): **unpatched** Kimina -> HTTP 500 / `infra_error` (`http_500`). **Patched** (local patch) -> structured error with explicit OOM signal -> wrapper `oom`.
- Strict REPL-kill test (1 REPL, verified PID/exe, SIGKILL mid-request): in-flight => structured `infra_error` (same `repl_uuid`), not ok, not 500; next batch succeeded; `sorry` result proved real checking. See `test/strict_kill_test.py`.
- Server unreachable mid-run: wrapper exits cleanly, rows marked `infra_error` (`server_unreachable`), no hang.

## Docs
- [`STATUS_CONTRACT.md`](STATUS_CONTRACT.md) — status enum + semantics
- [`LIKELY_CAUSE.md`](LIKELY_CAUSE.md) — stable cause values
- [`WORKER_MODEL.md`](WORKER_MODEL.md) — REPLs vs wrapper batching/timeout
- [`THREAT_MODEL.md`](THREAT_MODEL.md) — **read before running untrusted code**
- [`LIMITATIONS.md`](LIMITATIONS.md) — honest limits
- [`PINNED.md`](PINNED.md) — versions

## Non-goals
No GPU, no kernel rewrite, no verified evaluator, no ICC rework, no standalone CLI, no worktree isolation, no ProofGym rebuild.


## Status
Verified: status normalization (sorry/timeout/oom-signal/infra), budget/early-abort, 1-REPL strict kill attribution, systemd-run network isolation, RSS sampling mechanism. Not clean-box verified: setup.sh end-to-end, Docker build, concurrent multi-REPL kill attribution, memory-cap isolation on this host. See LIMITATIONS.md and test/ logs.


## Evidence (logs)
- Status/budget/early-abort/sorry-non-ok: `examples/`, `test/strict_kill_test.py`
- 1-REPL strict kill (PID-guarded): `test/strict_kill_test.py` (PASS; in-flight structured infra_error, next batch ok)
- Concurrent 4-REPL kill: `test/concurrent_kill.log` (1 infra_error, 7 ok, next batch ok; UUID->PID not provable via API)
- OOM patched vs unpatched: `test/oom_comparison.log`, `test/oom_patched.jsonl`
- RSS mechanism (vmrss 10ms sampling): `test/rss_per_snippet.log` (distinctness not demonstrated)
- Network isolation (systemd-run PrivateNetwork): `test/isolation_test.log`
- RLIMIT_AS / sandbox reality: `test/sandbox_test.log`
- setup pseudo-clean check (bwrap): `test/setup_bwrap.log` (NOT clean VM/full install)

## Limits (honest)
Not a container sandbox. OOM pool recovery may require server restart. Upstream OOM needs local patch. See `LIMITATIONS.md`, `THREAT_MODEL.md`, `PINNED.md`.
