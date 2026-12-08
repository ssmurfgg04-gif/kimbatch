# Limitations (read before trusting results)

## Deployment gates (v1.0.0)

**Gate A — clean-box setup (PASS).** Fresh GitHub Actions `ubuntu-24.04` runner: `setup.sh --check` + install + `setup.sh --verify` (real server + smoke corpus, no `infra_error`). Evidence: `test/setup_cleanbox.log`, `test/setup_verify.log`.

**Gate B — OOM/crash recovery end-to-end (PASS).** Fresh GitHub Actions `ubuntu-24.04` runner: 5 candidates, pos3 large-alloc REPL death under `MAX_REPL_MEM=8G`; c3 marked non-ok with `attempts>=2` (retry attempted; `recovered` true only if final is ok); c4/c5 succeeded with no manual restart. Evidence: `test/oom_recovery.log`, `test/oom_recovery.jsonl`.

## What this means (narrow claim)
v1.0.0 is defensible for **trusted AI-generated Lean 4 candidates in a controlled environment**: typed batch checking, budget/early-abort, sorry/admit non-ok, structured crash handling, and demonstrated recovery. It is **not** a sandboxed verifier for arbitrary untrusted input.

## Remaining limits
- **OOM/crash classification is best-effort.** The wrapper emits `oom` on explicit OOM signals or on positive-evidence no-output death (exit -9/-6/137/rlimit_as). Ambiguous no-output (`exit=None`/unknown) is reported as `infra_error/repl_no_output_exit` (intentional, to avoid false `oom`). The key guarantee is non-ok + recovery, which is proven (Gate B). Upstream patch (PR open, no maintainer response yet): https://github.com/project-numina/kimina-lean-server/pull/80 (`patches/kimina-oom-signal.patch`, applied by `setup.sh`; treat as carried fork patch until merged).
- **No full sandbox.** RLIMIT_AS memory cap is proven (Gate B). Network isolation / cgroup `MemoryMax` are host-dependent and were **not enforced** on the GitHub Actions runner (`test/sandbox_test.log`); local network block was observed earlier (`test/isolation_test.log`). No PID/filesystem/container isolation guarantee. Do not run arbitrary untrusted candidates. See `THREAT_MODEL.md`.
- **`peak_rss_mb` default is null (`rss_method=unavailable`).** Optional `--rss-method vmrss` is best-effort Linux `/proc` sampling; no precise per-snippet constant.
- **`kernel_reject` is reserved/not emitted** (mapped to `elab_error`). `sorry`/`admit` are non-ok.
- **Concurrent UUID->PID attribution limited** (Kimina API does not expose per-request REPL PID).
- **Invalid UTF-8 / invalid JSON input lines** are recorded as `infra_error` (`input_load_error`), not silently dropped.
- **No worktree isolation / no standalone verifier** (wrapper over Kimina REPL pool).
- **Upstream dependency:** local OOM patch is required until the upstream PR is merged; `setup.sh` applies it.
