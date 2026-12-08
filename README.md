<div align="center">

# kimbatch

**Batch-check AI-generated Lean 4 proofs with a typed status contract, budgets, and early abort — kernel as the final judge.**

[![status: v1.0.0-rc1](https://img.shields.io/badge/status-v1.0.0--rc1-yellow)](PINNED.md)
[![Lean](https://img.shields.io/badge/Lean-4.37.0--rc2-blue)](PINNED.md)
[![license: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

</div>

> [!WARNING]
> **Deployment gates open (v1.0.0-rc1).** Clean-box `setup.sh` and memory-capped sandbox are **unverified** in the development sandbox. Core wrapper behavior is verified on recorded runs. See [`PINNED.md`](PINNED.md#deployment-gates-blocking-for-v100) before claiming v1.0.0.

## The problem

AI can emit Lean candidates faster than a serial check loop can drain them. This wrapper keeps Kimina's REPL-pool/check model and adds the missing batch contract: normalized statuses, budget-as-status, early abort, priority ordering, JSONL output, and recovery hooks — with Lean's kernel as the final judge.

## Quickstart

```bash
# 1) Setup (prereqs + elan/REPL/Kimina + local OOM patch)
./setup.sh --check
# ./setup.sh   # full install (Gate A: clean-box unverified)

# 2) Run a batch against a running Kimina server
python3 kimina_batch.py --base http://127.0.0.1:8000 \
  --input test/smoke_corpus.jsonl --out results.jsonl \
  --timeout 30 --batch-size 1 --max-retries 1 --restart-on-crash

# 3) Inspect
head -n 2 results.jsonl
```

Expected output (one JSON object per line):

```json
{"schema_version":"1.0.0","id":"ok1","status":"ok","likely_cause":null,"wall_ms":42,"peak_rss_mb":null,"rss_method":"unavailable","recovered":false,"attempts":1}
{"schema_version":"1.0.0","id":"sorry1","status":"sorry","likely_cause":"contains_sorry","wall_ms":19,"peak_rss_mb":null,"rss_method":"unavailable","recovered":false,"attempts":1}
```

## What it does

| Feature | What you get |
|---|---|
| **Typed status contract** | `ok · sorry · elab_error · timeout · oom · infra_error · budget_exceeded · aborted · unsafe_rejected`. `sorry` and `admit` are **never** `ok`. |
| **Budget-as-status** | `--global-wall-secs` marks remaining work `budget_exceeded` (no silent truncation). |
| **Early abort** | `--early-abort` stops after first configured failure. |
| **Priority ordering** | `--order priority` controls dispatch order; ranking is never a verdict. |
| **OOM/crash recovery hooks** | `--max-retries`, `--restart-on-crash`, `--server-restart-cmd`; records `recovered`/`attempts`. |
| **RSS (opt-in)** | Default `rss_method=unavailable`. Optional `--rss-method vmrss` is best-effort Linux `/proc` sampling. |
| **No added trust** | Lean kernel is the final judge. `--reject-eval` is off-by-default heuristic, not a sandbox. |

## Status and known limitations (honest)

This is **v1.0.0-rc1**, not v1.0.0. Not "production-grade".

**Verified (recorded):**
- 1-REPL strict kill attribution (PID-guarded): structured `infra_error`, next batch succeeds (`test/strict_kill_test.py`).
- OOM patched vs unpatched: `oom` with local patch; HTTP 500/`infra_error` without (`test/oom_comparison.log`, `test/oom_patched.jsonl`).
- Budget/early-abort/sorry-non-ok/invalid UTF-8 handling (`examples/`, tests/logs).

**Deployment gates — open (blocking for v1.0.0):**

| Gate | Status | What flips it |
|---|---|---|
| **A. Clean-box `setup.sh`** | **UNVERIFIED** (bwrap `--check` only) | Run `./setup.sh && ./setup.sh --verify` on fresh Ubuntu 24.04; commit `test/setup_cleanbox.log`, `test/setup_verify.log`. |
| **B. Memory-capped sandbox** | **UNVERIFIED** (MemoryMax not enforced on this host) | Run under `systemd-run --user --scope -p MemoryMax=2G -p PrivateNetwork=yes ...`; commit `test/sandbox_test.log`. |

**Other limits:** `kernel_reject` reserved/not emitted; upstream OOM needs local patch (PR: https://github.com/project-numina/kimina-lean-server/pull/80); recovery mechanism not cleanly end-to-end demonstrated in sandbox; concurrent UUID->PID attribution limited; no container sandbox.

See [`LIMITATIONS.md`](LIMITATIONS.md), [`PINNED.md`](PINNED.md), [`THREAT_MODEL.md`](THREAT_MODEL.md), [`STATUS_CONTRACT.md`](STATUS_CONTRACT.md).

## What it doesn’t do

- No GPU path / kernel speedup / verified evaluator.
- No standalone verifier (wraps Kimina) and no worktree isolation.
- No sandbox beyond process-level hardening recipes; do not run untrusted candidates.
- Does not claim production-grade.

## Evidence (logs)

- `test/strict_kill_test.py` / `test/concurrent_kill.log`
- `test/oom_comparison.log` / `test/oom_patched.jsonl` / `test/oom_recovery.log`
- `test/rss_per_snippet.log` / `test/isolation_test.log` / `test/sandbox_test.log`
- `test/setup_bwrap.log` / `test/upstream_status.md`

## License

MIT (`LICENSE`).
