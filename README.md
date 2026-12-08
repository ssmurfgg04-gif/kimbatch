<div align="center">

# kimbatch

**Batch-check AI-generated Lean 4 proofs with a typed status contract, budgets, and early abort — kernel as the final judge.**

[![status: v1.0.0](https://img.shields.io/badge/status-v1.0.0-green)](PINNED.md)
[![Lean](https://img.shields.io/badge/Lean-4.37.0--rc2-blue)](PINNED.md)
[![license: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

</div>

> [!NOTE]
> **v1.0.0 (narrow claim).** Defensible for **trusted AI-generated Lean 4 candidates in a controlled environment**. Gates A/B evidenced on fresh GitHub Actions `ubuntu-24.04` runners. Not a sandboxed verifier for arbitrary untrusted input. See [`LIMITATIONS.md`](LIMITATIONS.md).

## The problem

AI can emit Lean candidates faster than a serial check loop can drain them. This wrapper keeps Kimina's REPL-pool/check model and adds the missing batch contract: normalized statuses, budget-as-status, early abort, priority ordering, JSONL output, and recovery hooks — with Lean's kernel as the final judge.

## Quickstart

```bash
# 1) Setup (prereqs + elan/REPL/Kimina + local OOM patch)
./setup.sh --check
# ./setup.sh   # full install (Gate A verified on clean runner)
# ./setup.sh --verify  # start server + smoke corpus (no infra_error)

# 2) Run a batch against a running Kimina server
python3 kimina_batch.py --base http://127.0.0.1:8000 \
  --input test/smoke_corpus.jsonl --out results.jsonl \
  --timeout 30 --batch-size 1 --max-retries 1 --restart-on-crash

# 3) Inspect
head -n 2 results.jsonl
```

Expected output (one JSON object per line):

```json
{"schema_version":"1.1.0","id":"ok1","status":"ok","likely_cause":null,"body_ms":40,"header_ms":2,"queue_ms":0,"total_ms":42,"wall_ms":42,"peak_rss_mb":null,"rss_method":"unavailable","recovered":false,"attempts":1}
{"schema_version":"1.1.0","id":"sorry1","status":"sorry","likely_cause":"sorry","body_ms":19,"header_ms":0,"queue_ms":0,"total_ms":19,"wall_ms":19,"peak_rss_mb":null,"rss_method":"unavailable","recovered":false,"attempts":1}
```

## What it does

| Feature | What you get |
|---|---|
| **Typed status contract** | `ok · sorry · elab_error · timeout · oom · infra_error · budget_exceeded · aborted · unsafe_rejected`. `sorry` and `admit` are **never** `ok`. |
| **Budget-as-status** | `--global-wall-secs` marks remaining work `budget_exceeded` (no silent truncation). |
| **Early abort** | `--early-abort` stops after first configured failure. |
| **Priority ordering** | `--order priority` controls dispatch order; ranking is never a verdict. |
| **OOM/crash recovery hooks** | `--max-retries`, `--restart-on-crash`, `--server-restart-cmd`; records `recovered`/`attempts`. |
| **RSS (opt-in)** | Default `vmrss` on Linux (best-effort `/proc` sampling), `unavailable` otherwise; `--no-rss` disables. |
| **Retry policy** | Deterministic results (`sorry`/`elab_error`/`module_not_found`) are never retried; transient failures get exactly one retry (`--max-retries`). |
| **Dedupe** | Content-hash dedupe on by default (`--no-dedupe` disables): identical normalized inputs emit one record with `duplicates:[ids]`. |
| **No added trust** | Lean kernel is the final judge. `--reject-eval` is off-by-default heuristic, not a sandbox. |

## Speedup

**~19x per tested file.** On `PowerBoundedUnipotent.lean`, serial `lake env lean` took `23.97s`; warmed kimbatch with `workers=4` took `1.25s`, with output unchanged. [Measurement and raw evidence](benchmarks/representative-single-file-20261208/).

## Status and limitations (honest)

**v1.0.0 (narrow claim).** Trusted AI-generated candidates, controlled environment.

**Verified (GitHub Actions `ubuntu-24.04`):**
- Gate A: clean-box `setup.sh` + `setup.sh --verify` (real server + smoke corpus, no `infra_error`) — `test/setup_cleanbox.log`, `test/setup_verify.log`.
- Gate B: forced REPL death at position 3; c3 marked non-ok (`oom`/`infra_error` depending on signal) with `attempts>=2`; c4/c5 succeeded with no manual restart — `test/oom_recovery.log`, `test/oom_recovery.jsonl`.
- 1-REPL strict kill probe (dev log): structured non-ok on forced REPL kill and next batch succeeds (`test/strict_kill_test.py`, `test/concurrent_kill.log`; probe, not a CI gate).

**Known limits (not hidden):**
- OOM/crash classification best-effort (`oom` or `infra_error` depending on death signal); non-ok + recovery proven.
- No full sandbox for arbitrary untrusted input (RLIMIT_AS proven; network/cgroup isolation host-dependent). See `THREAT_MODEL.md`.
- `kernel_reject` reserved/not emitted; concurrent UUID->PID attribution limited; `peak_rss_mb` best-effort (`vmrss` default on Linux, null when unsampled).
- Upstream OOM patch: https://github.com/project-numina/kimina-lean-server/pull/80

See [`LIMITATIONS.md`](LIMITATIONS.md), [`PINNED.md`](PINNED.md), [`THREAT_MODEL.md`](THREAT_MODEL.md), [`STATUS_CONTRACT.md`](STATUS_CONTRACT.md).

**`ok` meaning:** Lean accepted the snippet with no error/sorry. It does **not** verify the intended theorem statement or audit axioms.

## What it doesn’t do

- No GPU path / kernel speedup / verified evaluator.
- No standalone verifier (wraps Kimina) and no worktree isolation.
- No container-grade sandbox for arbitrary untrusted candidates (RLIMIT_AS proven; network/cgroup isolation host-dependent).
- No "prove-everything" claim beyond what logs show.

## Evidence (logs)

- `test/setup_cleanbox.log` / `test/setup_verify.log` (Gate A)
- `test/oom_recovery.log` / `test/oom_recovery.jsonl` (Gate B)
- `test/strict_kill_test.py` / `test/concurrent_kill.log`
- `test/oom_comparison.log` / `test/oom_patched.jsonl`
- `test/sandbox_test.log` / `test/upstream_status.md`

## License

MIT (`LICENSE`).
