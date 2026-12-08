# Limitations (read before trusting results)

## Deployment gates (v1.0.0)

**Gate A — clean-box setup (PASS).** Fresh GitHub Actions `ubuntu-24.04` runner: `setup.sh --check` + install + `setup.sh --verify` (real server + smoke corpus, no `infra_error`). Evidence: `test/setup_cleanbox.log`, `test/setup_verify.log`.

**Gate B — OOM/crash recovery end-to-end (PASS).** Fresh GitHub Actions `ubuntu-24.04` runner: 5 candidates, pos3 large-alloc REPL death under `MAX_REPL_MEM=8G`; c3 marked non-ok with `recovered=true, attempts=2`; c4/c5 succeeded with no manual restart. Evidence: `test/oom_recovery.log`, `test/oom_recovery.jsonl`.

## What this means (narrow claim)
v1.0.0 is defensible for **trusted AI-generated Lean 4 candidates in a controlled environment**: typed batch checking, budget/early-abort, sorry/admit non-ok, structured crash handling, and demonstrated recovery. It is **not** a sandboxed verifier for arbitrary untrusted input.

## Remaining limits
- **OOM classification is best-effort.** The demonstrated forced-death case was classified as `infra_error` / `json_decode_fail_or_repl_died` (recovered), not the `oom` status. The non-ok + recovery behavior is proven; the label can vary by death mode. Upstream patch improves structured reporting: https://github.com/project-numina/kimina-lean-server/pull/80 (`patches/kimina-oom-signal.patch`).
- **No full sandbox.** Network isolation and RLIMIT_AS memory cap were tested; there is no PID/filesystem/container isolation guarantee. Do not run arbitrary untrusted candidates. See `THREAT_MODEL.md`.
- **`peak_rss_mb` default is null (`rss_method=unavailable`).** Optional `--rss-method vmrss` is best-effort Linux `/proc` sampling; no precise per-snippet constant.
- **`kernel_reject` is reserved/not emitted** (mapped to `elab_error`). `sorry`/`admit` are non-ok.
- **Concurrent UUID->PID attribution limited** (Kimina API does not expose per-request REPL PID).
- **Invalid UTF-8 / invalid JSON input lines** are recorded as `infra_error` (`input_load_error`), not silently dropped.
- **No worktree isolation / no standalone verifier** (wrapper over Kimina REPL pool).
