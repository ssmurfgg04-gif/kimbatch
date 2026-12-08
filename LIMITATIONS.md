# Limitations (read before trusting results)

## Deployment gates (blocking for v1.0.0)

**Gate A — clean-box setup (UNVERIFIED).** Recipe: fresh Ubuntu 24.04 with only `git,curl,build-essential,python3,python3-venv,pkg-config,libssl-dev`; run `./setup.sh && ./setup.sh --verify`; commit `test/setup_cleanbox.log` and `test/setup_verify.log`. Current evidence: bwrap pseudo-clean `--check` only (`test/setup_bwrap.log`).

**Gate B — memory-capped sandbox (UNVERIFIED).** Recipe: run batch under `systemd-run --user --scope -p MemoryMax=2G -p PrivateNetwork=yes ...` (or built Docker `--memory=2g --network=none`); confirm over-limit alloc is killed and next candidate succeeds; commit `test/sandbox_test.log`. Current evidence: network block proven; `MemoryMax` not enforced on this host; RLIMIT_AS/OOM recovery mechanism evidenced but not clean-box/cgroup-proven.

Status: v1.0.0-rc1. Core verified; both gates open. Do not tag v1.0.0 until both logs are green.

- **Not "production-grade".** Useful for the AI-generate→check→feedback loop on trusted candidates; deployment gates above remain open.
- **OOM not cleanly detected upstream.** Without local patch, OOM/REPL death can surface as HTTP 500 / `infra_error`. Local patch makes it structured (`oom`/`repl_crash_after_large_alloc_or_oom_signal`). Patch: `patches/kimina-oom-signal.patch`; upstream PR: https://github.com/project-numina/kimina-lean-server/pull/80 (`test/upstream_status.md`).
- **OOM pool recovery:** mechanism implemented (`--max-retries`, `--restart-on-crash`, `--server-restart-cmd`, `recovered/attempts` fields). Clean 5-candidate end-to-end OOM-position recovery not demonstrated in this sandbox (`test/oom_recovery.log`). Structured crash + next-batch-succeeds evidenced (`test/strict_kill_test.py`, `test/oom_comparison.log`).
- **`peak_rss_mb` default is null (`rss_method=unavailable`).** Optional `--rss-method vmrss` gives best-effort Linux `/proc` VmRSS peak sampling; VmHWM clear_refs was unreliable on this kernel and distinctness was not demonstrated (`test/rss_per_snippet.log`). Do not treat as a precise per-snippet constant.
- **REPL-death recovery verified (strict, 1-REPL).** SIGKILL of verified REPL PID mid-request produced structured `infra_error` (not ok, not 500) for in-flight request, and next batch succeeded with a real checked `sorry` (`test/strict_kill_test.py`). Concurrent 4-REPL kill showed 1 infra_error + 7 ok + next batch ok, but UUID->PID attribution not provable via API (`test/concurrent_kill.log`).
- **Server restart mid-batch:** wrapper retries a batch once; if still unreachable it exits cleanly and marks affected rows `infra_error` (`server_unreachable`), no hang.
- **No sandbox.** See `THREAT_MODEL.md`. `--reject-eval` is heuristic only. Network isolation via systemd-run was tested; MemoryMax not enforced on this host.
- **Concurrency model:** REPL-pool only (Kimina). No worktree isolation. No standalone CLI.
- **Invalid UTF-8 / invalid JSON input lines** are recorded as `infra_error` with `likely_cause:"input_load_error"` (decoded with replacement for identification), not silently dropped.
- **`kernel_reject` is reserved/not emitted** (mapped to `elab_error`). `sorry`/`admit` are non-ok. `comments_only` can be `elab_error` (Lean parser), empty file `ok`.
