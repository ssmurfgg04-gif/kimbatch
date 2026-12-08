#!/usr/bin/env bash
set -euo pipefail
# Bootstrap for local Kimina+REPL wrapper (Linux x86_64).
# Prereqs (must exist): git, curl, python3, python3-venv, build-essential/clang toolchain, pkg-config, libssl-dev.
# Gate A clean-box verified on ubuntu-24.04 (GitHub Actions); see LIMITATIONS.md / test/setup_verify.log.

MODE="install"
if [[ "${1:-}" == "--check" ]]; then MODE="check"; fi
if [[ "${1:-}" == "--verify" ]]; then MODE="verify"; fi

ROOT="${ROOT:-$PWD/.kimina-batchcheck-env}"
REPL_COMMIT="${REPL_COMMIT:-7cd717a51e67c03a812db605c9a3478b3c1d6bce}" # pinned known-good; override with REPL_COMMIT=master to float
KIMINA_COMMIT="${KIMINA_COMMIT:-fb2393de3461db35eda4c714e3fd21187e92ec90}" # pinned known-good; override with KIMINA_COMMIT=main to float
LEAN_TOOLCHAIN="${LEAN_TOOLCHAIN:-leanprover/lean4:v4.37.0-rc2}"

need() { command -v "$1" >/dev/null 2>&1 || { echo "MISSING: $1" >&2; exit 2; }; }
need git; need curl; need python3
if [[ "$MODE" == "check" ]]; then echo "prereqs OK"; exit 0; fi

mkdir -p "$ROOT"
export PATH="$HOME/.elan/bin:$PATH"
if ! command -v elan >/dev/null 2>&1; then
  curl -sSf https://raw.githubusercontent.com/leanprover/elan/master/elan-init.sh | sh -s -- -y --default-toolchain "$LEAN_TOOLCHAIN"
  export PATH="$HOME/.elan/bin:$PATH"
fi
elan toolchain install "$LEAN_TOOLCHAIN" >/dev/null || true

if [ ! -d "$ROOT/repl" ]; then git clone https://github.com/leanprover-community/repl.git "$ROOT/repl"; fi
(cd "$ROOT/repl" && git fetch --all && git checkout "$REPL_COMMIT" && echo "$LEAN_TOOLCHAIN" > lean-toolchain && lake build)

if [ ! -d "$ROOT/kimina" ]; then git clone https://github.com/Project-Numina/kimina-lean-server.git "$ROOT/kimina"; fi
(cd "$ROOT/kimina" && git fetch --all && git checkout "$KIMINA_COMMIT")

python3 -m venv "$ROOT/venv"
. "$ROOT/venv/bin/activate"
pip install -U pip
pip install -r "$ROOT/kimina/requirements.txt"
pip install -r "$(dirname "$0")/requirements.txt" || true
pip install kimina-client
(cd "$ROOT/kimina" && cp -n .env.template .env || true)
(cd "$ROOT/kimina" && "$ROOT/venv/bin/prisma" generate --schema prisma/schema.prisma --generator client)

mkdir -p "$ROOT/probeproj"
printf '%s\n' "$LEAN_TOOLCHAIN" > "$ROOT/probeproj/lean-toolchain"
cat > "$ROOT/probeproj/lakefile.lean" <<'LAKE'
import Lake
open Lake DSL
package probeproj where
@[default_target] lean_lib Probe where
LAKE
cat > "$ROOT/probeproj/Probe.lean" <<'LEAN'
def hello : Nat := 1
LEAN
(cd "$ROOT/probeproj" && lake build)

# Apply local OOM-signal patch (MANDATORY for clean oom status; fail if it doesn't apply cleanly)
PATCH="$(cd "$(dirname "$0")" && pwd)/patches/kimina-oom-signal.patch"
cd "$ROOT/kimina"
if git apply --check "$PATCH" 2>/dev/null; then
  git apply "$PATCH"
  echo "PATCH_APPLIED=1"
elif git apply --reverse --check "$PATCH" 2>/dev/null; then
  echo "PATCH_ALREADY_APPLIED=1"
else
  echo "ERROR: OOM patch does not apply cleanly to this Kimina commit. Pin KIMINA_COMMIT or update patch." >&2
  exit 3
fi
echo "KIMINA_COMMIT=$(git rev-parse HEAD)" > "$ROOT/pinned_kimina_commit.txt"
cd - >/dev/null

echo "Setup complete. REPL=$ROOT/repl/.lake/build/bin/repl PROJECT=$ROOT/probeproj"

if [[ "$MODE" == "verify" ]]; then
  export PATH="$HOME/.elan/bin:$PATH"
  export LEAN_SERVER_REPL_PATH="$ROOT/repl/.lake/build/bin/repl"
  export LEAN_SERVER_PROJECT_DIR="$ROOT/probeproj"
  export LEAN_SERVER_MAX_REPLS=1
  export LEAN_SERVER_MAX_WAIT=60
  export LEAN_SERVER_LOG_LEVEL=ERROR
  export LEAN_SERVER_ENVIRONMENT=dev
  export LEAN_SERVER_DATABASE_URL=
  export KIMINA_OOM_PATCH=1
  (cd "$ROOT/kimina" && "$ROOT/venv/bin/python" -m server > /tmp/kimina_verify_server.log 2>&1 & echo $! > /tmp/kimina_verify.pid)
  READY=0
  for i in $(seq 1 120); do
    if curl -s http://127.0.0.1:8000/health >/dev/null 2>&1; then echo READY; READY=1; break; fi
    sleep 2
  done
  if [ "$READY" != "1" ]; then echo 'SERVER_NOT_READY'; tail -40 /tmp/kimina_verify_server.log || true; exit 1; fi
  "$ROOT/venv/bin/python" "$(dirname "$0")/kimina_batch.py" --base http://127.0.0.1:8000 --input "$(dirname "$0")/test/smoke_corpus.jsonl" --out /tmp/smoke_out.jsonl --timeout 30 --batch-size 2 --max-retries 1
  python3 -c "import json; rows=[json.loads(l) for l in open('/tmp/smoke_out.jsonl')]; statuses=[r['status'] for r in rows]; bad=[s for s in statuses if s=='infra_error']; assert len(rows)>0; assert not bad, bad; assert 'ok' in statuses; print('VERIFY_OK rows=',len(rows),'statuses=',statuses)"
  kill "$(cat /tmp/kimina_verify.pid)" 2>/dev/null || true
fi
