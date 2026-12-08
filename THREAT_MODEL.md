# Threat model / isolation

**This tool does not provide container-grade sandboxing. Candidates run as the user running the Lean REPL/Kimina server. Intended for AI-generated proofs from a trusted generator in a controlled environment. Do not point at arbitrary untrusted input without isolation.**

## What is proven

- **Memory limit (proven):** Kimina/REPL `MAX_REPL_MEM` (RLIMIT_AS). Gate B forced a large-alloc REPL death under 8G; wrapper recovered and next candidates succeeded (`test/oom_recovery.log`).
- **Network isolation (local test only):** `systemd-run --user -p PrivateNetwork=yes` blocked outbound curl on the dev host (`test/isolation_test.log`). The same check was **not enforced** on the GitHub Actions runner (curl succeeded; `test/sandbox_test.log`). Treat as host-dependent.

## Recommended process-level hardening (best-effort)

Wrap the **Kimina server/REPL process** (the component that executes candidate code), not the wrapper client. Wrapping only the client does not sandbox candidate execution.

Example shape (adjust paths/env; verify on your host):

```bash
# Run the server under systemd hardening (same host/user as REPL).
# Note: PrivateNetwork=yes blocks outbound network but also requires client/server
# communication to remain functional for your setup; verify before relying on it.
systemd-run --user --unit=kimina-sandbox \
  -p MemoryMax=2G -p NoNewPrivileges=yes -p PrivateTmp=true \
  -- <kimina-server start command>
```

This is process-level hardening, not a full container security boundary. RLIMIT_AS (`LEAN_SERVER_MAX_REPL_MEM`) is the proven memory cap (Gate B). Network/cgroup enforcement is host-dependent.

## Optional stronger isolation (not CI-verified)

Run the **server+REPL** inside a container/VM with no outbound network, read-only FS where possible, and resource limits. A client-only container does not sandbox candidate execution. Dockerfile is not shipped/verified here.

## Heuristic prefilter (not a sandbox)

`kimina_batch.py --reject-eval` rejects candidates containing tokens like `#eval`, `#run_cmd`/`#run`, `native_decide`, `unsafe `, `IO.Process`, `IO.FS` (heuristic string scan). **Off by default. Not a sandbox.** It can miss indirect/obfuscated cases (e.g. macro-expanded `run_cmd`, elaboration/`elab` commands, `open IO` then process execution) and may reject legitimate proofs.
