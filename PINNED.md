# Pinned versions / environment

## Deployment gates (blocking for v1.0.0)

**Gate A — clean-box setup (UNVERIFIED).** Recipe: fresh Ubuntu 24.04 with only `git,curl,build-essential,python3,python3-venv,pkg-config,libssl-dev`; run `./setup.sh && ./setup.sh --verify`; commit `test/setup_cleanbox.log` and `test/setup_verify.log`. Current evidence: bwrap pseudo-clean `--check` only (`test/setup_bwrap.log`).

**Gate B — memory-capped sandbox (UNVERIFIED).** Recipe: run batch under `systemd-run --user --scope -p MemoryMax=2G -p PrivateNetwork=yes ...` (or built Docker `--memory=2g --network=none`); confirm over-limit alloc is killed and next candidate succeeds; commit `test/sandbox_test.log`. Current evidence: network block proven; `MemoryMax` not enforced on this host; RLIMIT_AS/OOM recovery mechanism evidenced but not clean-box/cgroup-proven.

Status: v1.0.0-rc1. Core verified; both gates open. Do not tag v1.0.0 until both logs are green.

- OS tested: Arch Linux (CachyOS) x86_64, kernel 7.3.6-3-cachyos (2026-12-08).
- Clean-box setup.sh: NOT executed. Pseudo-clean `setup.sh --check` passed under bwrap (`test/setup_bwrap.log`). NOT a fresh VM.
- Lean toolchain (probe): `leanprover/lean4:v4.37.0-rc2`
- REPL: `leanprover-community/repl` (clone 2026-12-08, local build at `<work>/repl`)
- Kimina: `Project-Numina/kimina-lean-server` (clone 2026-12-08; local patched source at `<kimina-src>`)
- Patch: `patches/kimina-oom-signal.patch` (real unified diff; applied manually in this session; `setup.sh` applies with `git apply --check`). Upstream PR: https://github.com/project-numina/kimina-lean-server/pull/80
- Docker: not available; Dockerfile removed (untested skeleton).
- Isolation tested: `systemd-run --user --pipe -p PrivateNetwork=yes` blocked curl (`test/isolation_test.log`). `MemoryMax` not enforced on this host.
- RLIMIT_AS: Kimina `MAX_REPL_MEM` used (512M test) — REPL killed on over-allocation; pool recovery can require restart (`test/sandbox_test.log`).

## Unverified / partial gaps (marked, not softened)
- `setup.sh` full clean-box install+verify (only `--check` under bwrap).
- Docker build/run.
- Concurrent multi-REPL kill: 1 kill yielded 1 infra_error + 7 ok + next batch ok (`test/concurrent_kill.log`) but UUID->PID attribution not provable from Kimina API (no per-request PID exposed).
- RSS distinctness: default `rss_method=unavailable` (no misleading constant). Optional vmrss sampling exists but distinctness not demonstrated (`test/rss_per_snippet.log`).
- OOM: patched returns oom (`test/oom_patched.jsonl`); unpatched returns http_500 infra_error (`test/oom_comparison.log`, `test/oom_unpatched.log`). Pool may need restart after OOM.
- OOM pool recovery: mechanism implemented (`--max-retries/--restart-on-crash/--server-restart-cmd`, `recovered/attempts` fields) but clean 5-candidate end-to-end demo not produced in sandbox (`test/oom_recovery.log`).
