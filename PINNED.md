# Pinned versions / environment

## Deployment gates

**Gate A — clean-box setup (PASS).** Proven on GitHub Actions `ubuntu-24.04` runner (fresh): `setup.sh` + `setup.sh --verify` (real Kimina server + smoke corpus, no `infra_error`). Evidence: `test/setup_cleanbox.log`, `test/setup_verify.log`, `test/setup_smoke_out.jsonl`.

**Gate B — OOM/crash recovery end-to-end (PASS).** Proven on GitHub Actions `ubuntu-24.04` runner: 5 candidates, position 3 forced a large-alloc REPL death under `LEAN_SERVER_MAX_REPL_MEM=8G`; wrapper marked c3 non-ok (`attempts>=2`), restarted pool, and c4/c5 succeeded with no manual restart. Evidence: `test/oom_recovery.log`, `test/oom_recovery.jsonl`, `test/oom_recovery_server.log`.

**Sandbox/isolation note (narrow claim).** Memory limit enforced via Kimina/REPL `MAX_REPL_MEM` (RLIMIT_AS) — proven by Gate B (forced death under 8G, recovery). Network isolation: `systemd-run --user -p PrivateNetwork=yes` blocked curl in local test but was **not enforced** on the GitHub Actions runner (curl succeeded; see `test/sandbox_test.log`). `MemoryMax` cgroup was **not enforced** on the GitHub Actions runner. No PID/filesystem/container isolation claimed. See `THREAT_MODEL.md`.

- OS CI: Ubuntu 24.04 (GitHub Actions runner), 2026-12-08.
- Dev OS (earlier probes): Arch Linux x86_64.
- Lean toolchain (probe): `leanprover/lean4:v4.37.0-rc2`
- REPL: `leanprover-community/repl` pinned in setup.sh to `7cd717a51e67c03a812db605c9a3478b3c1d6bce` (override via `REPL_COMMIT`)
- Kimina: `Project-Numina/kimina-lean-server` pinned in setup.sh to `fb2393de3461db35eda4c714e3fd21187e92ec90` (override via `KIMINA_COMMIT`)
- OOM patch: `patches/kimina-oom-signal.patch` (applied by setup.sh). Upstream PR: https://github.com/project-numina/kimina-lean-server/pull/80 (`test/upstream_status.md`, PR currently open).

## Known limits (honest)
- OOM/crash classification is best-effort: `oom` only on explicit OOM signal or positive-evidence no-output death (exit -9/-6/137/rlimit_as). Ambiguous no-output (`exit=None`) is reported as `infra_error/repl_no_output_exit` (honest). Gate B proves non-ok + retry/recovery and that c4/c5 succeed after crash; status label may be `oom` or `infra_error` depending on signal.
- `kernel_reject` reserved/not emitted (mapped to `elab_error`).
- `peak_rss_mb` default `rss_method=unavailable` (no misleading constant).
- Concurrent UUID->PID attribution limited (API does not expose per-request REPL PID).
- No full sandbox for arbitrary untrusted input.
