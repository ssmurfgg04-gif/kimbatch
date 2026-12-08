# Upstream status (Kimina OOM/REPL-death structured error)

- Upstream repo: https://github.com/project-numina/kimina-lean-server
- PR: https://github.com/project-numina/kimina-lean-server/pull/80
- Title: "fix: return structured error on REPL death (OOM/RLIMIT_AS/SIGKILL)"
- Patch: `patches/kimina-oom-signal.patch`
- Status: PR opened 2026-12-08 (no merge/review at time of writing).

Local workaround: `setup.sh` applies the patch; wrapper supports `KIMINA_OOM_PATCH` and records `oom_available`.
