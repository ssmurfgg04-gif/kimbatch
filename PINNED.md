# Pinned versions / environment

## Deployment gates

**Gate A — clean-box setup (PASS).** Proven on GitHub Actions `ubuntu-24.04` runner (fresh): `setup.sh` + `setup.sh --verify` (real Kimina server + smoke corpus, no `infra_error`). Evidence: `test/setup_cleanbox.log`, `test/setup_verify.log`, `test/setup_smoke_out.jsonl`.

**Gate B — OOM/crash recovery end-to-end (PASS).** Proven on GitHub Actions `ubuntu-24.04` runner: 5 candidates, position 3 forced a large-alloc REPL death under `LEAN_SERVER_MAX_REPL_MEM=8G`; wrapper marked c3 non-ok (`recovered=true, attempts=2`), restarted pool, and c4/c5 succeeded with no manual restart. Evidence: `test/oom_recovery.log`, `test/oom_recovery.jsonl`, `test/oom_recovery_server.log`.

**Sandbox note (narrow claim).** Network isolation tested (`systemd-run --user -p PrivateNetwork=yes`, `test/sandbox_test.log`). Memory limit enforced via Kimina/REPL `MAX_REPL_MEM` (RLIMIT_AS). No full PID/filesystem/container isolation is claimed; see `THREAT_MODEL.md`.

- OS CI: Ubuntu 24.04 (GitHub Actions runner), 2026-12-08.
- Dev OS (earlier probes): Arch Linux x86_64.
- Lean toolchain (probe): `leanprover/lean4:v4.37.0-rc2`
- REPL: `leanprover-community/repl` (master at setup time)
- Kimina: `Project-Numina/kimina-lean-server` (main at setup time; pinned commit recorded by setup.sh at install)
- OOM patch: `patches/kimina-oom-signal.patch` (applied by setup.sh). Upstream PR: https://github.com/project-numina/kimina-lean-server/pull/80 (`test/upstream_status.md`).

## Known limits (honest)
- OOM classification is best-effort: this run classified the forced death as `infra_error/json_decode_fail_or_repl_died` (recovered), not the `oom` status; the blocking/recovery behavior is proven.
- `kernel_reject` reserved/not emitted (mapped to `elab_error`).
- `peak_rss_mb` default `rss_method=unavailable` (no misleading constant).
- Concurrent UUID->PID attribution limited (API does not expose per-request REPL PID).
- No full sandbox for arbitrary untrusted input.
