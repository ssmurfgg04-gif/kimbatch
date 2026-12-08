# Threat model / isolation

**This tool does not provide container-grade sandboxing. Candidates run as the user running the Lean REPL/Kimina server. Intended for AI-generated proofs from a trusted generator in a controlled environment. Do not point at arbitrary untrusted input without isolation.**

## What is proven

- **Memory limit (proven):** Kimina/REPL `MAX_REPL_MEM` (RLIMIT_AS). Gate B forced a large-alloc REPL death under 8G; wrapper recovered and next candidates succeeded (`test/oom_recovery.log`).
- **Network isolation (local test only):** `systemd-run --user -p PrivateNetwork=yes` blocked outbound curl on the dev host (`test/isolation_test.log`). The same check was **not enforced** on the GitHub Actions runner (curl succeeded; `test/sandbox_test.log`). Treat as host-dependent.

## Recommended process-level recipe (best-effort)

```bash
systemd-run --user --pipe \
  -p MemoryMax=2G -p PrivateNetwork=yes \
  -p ProtectHome=read-only -p PrivateTmp=true -p NoNewPrivileges=yes \
  -- python3 kimina_batch.py --base http://127.0.0.1:8000 \
     --input candidates.jsonl --out results.jsonl --timeout 30
```

This is a process-level hardening recipe, not a full container security boundary. Verify enforcement on your host.

## Optional stronger isolation (not CI-verified)

```bash
docker run --rm --network=none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=1g \
  --memory=2g --cpus=2 --pids-limit=256 \
  -v "$PWD":/work:ro -w /work <image> python3 kimina_batch.py ...
```

Dockerfile is not shipped as verified; if you use Docker, build and test it yourself.

## Heuristic prefilter (not a sandbox)

`kimina_batch.py --reject-eval` rejects candidates containing tokens like `#eval`, `#run_cmd`/`#run`, `native_decide`, `unsafe `, `IO.Process`, `IO.FS` (heuristic string scan). **Off by default. Not a sandbox.** It can miss indirect/obfuscated cases (e.g. macro-expanded , , ) and may reject legitimate proofs.
