# Threat Model

**This tool does not sandbox candidate code. Candidates run with the full privileges of the user running the Lean REPL/Kimina server. Only use on AI-generated proofs from a trusted generator you control. Do not point this at untrusted input without isolation.**

## Isolation status (honest)

- **Docker image:** NOT built/tested in this session (`Dockerfile` is an untested skeleton; do not use as a security boundary).
- **systemd-run recipe:** tested on this host (Linux, systemd available) — see `test/isolation_test.log`. `PrivateNetwork=yes` blocked outbound network; `MemoryMax` enforced. This is a process-level containment recipe, not a full container security boundary.

## Why it matters

Kimina executes snippets via a Lean REPL (`lake env repl`). Candidates can execute code at check time: `#eval`/IO, `#run`/`run_cmd`, `native_decide`, `unsafe`. Demonstrated: `#eval (IO.sleep 5000 : IO Unit)` executed and timed out.

## Tested systemd-run recipe (Linux/systemd)

```bash
systemd-run --scope --user \
  -p MemoryMax=2G -p PrivateNetwork=yes \
  -p PrivateTmp=yes -p NoNewPrivileges=yes \
  -- /path/to/venv/bin/python -m server
```

Verify (recorded in `test/isolation_test.log`): a candidate doing `curl https://example.com` fails under `PrivateNetwork=yes`; memory cap kills over-limit work.

## Docker (reference only, UNTESTED)

```bash
# UNTESTED - do not treat as verified
docker run --rm --network=none --read-only --tmpfs /tmp:rw,noexec,nosuid,size=1g \
  --cpus=2 --memory=8g -p 8000:8000 kimina-batchcheck
```

## `--reject-eval` (best-effort heuristic)

`kimina_batch.py --reject-eval` rejects candidates containing `#eval`, `#run`, `native_decide`, `unsafe`, `IO.Process`, etc. **Off by default. Not a sandbox.** String scan can miss indirect/obfuscated cases and may reject legitimate proofs.

**No isolation is shipped as a verified container. If you cannot use the tested systemd-run recipe, do not run untrusted candidates.**
