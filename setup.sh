#!/usr/bin/env bash
set -euo pipefail
# Bootstrap for local Kimina+REPL wrapper (Linux x86_64).
# Prereqs (must exist): git, curl, python3, python3-venv, build-essential/clang toolchain, pkg-config, libssl-dev.
# Gate A clean-box verified on ubuntu-24.04 (GitHub Actions); see LIMITATIONS.md / test/setup_verify.log.

MODE="install"
LEAN_VERSION=""
args=("$@")
for ((i=0; i<${#args[@]}; i++)); do
  case "${args[$i]}" in
    --check) MODE="check" ;;
    --verify) MODE="verify" ;;
    --lean) LEAN_VERSION="${args[$((i+1))]:-}"; i=$((i+1)) ;;
    --lean=*) LEAN_VERSION="${args[$i]#--lean=}" ;;
  esac
done

ROOT="${ROOT:-$PWD/.kimina-batchcheck-env}"
REPL_COMMIT="${REPL_COMMIT:-7cd717a51e67c03a812db605c9a3478b3c1d6bce}" # pinned known-good; override with REPL_COMMIT=master to float
KIMINA_COMMIT="${KIMINA_COMMIT:-fb2393de3461db35eda4c714e3fd21187e92ec90}" # pinned known-good; override with KIMINA_COMMIT=main to float
LEAN_TOOLCHAIN="${LEAN_TOOLCHAIN:-leanprover/lean4:v4.37.0-rc2}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
COMPAT_JSON="$SCRIPT_DIR/lean_compat.json"
if [[ -n "$LEAN_VERSION" ]]; then
  if [[ ! -f "$COMPAT_JSON" ]]; then echo "ERROR: --lean specified but $COMPAT_JSON not found" >&2; exit 2; fi
  MAP=$(python3 -c "import json,sys; j=json.load(open(sys.argv[1])); v=sys.argv[2]; c=j.get(v) or j.get('v'+v); print('UNKNOWN' if not c else (c.get('repl','')+'|'+c.get('kimina','')+'|'+c.get('lean_toolchain','')) )" "$COMPAT_JSON" "$LEAN_VERSION")
  if [[ "$MAP" == "UNKNOWN" ]]; then
    echo "ERROR: unknown Lean version '$LEAN_VERSION'. Supported: $(python3 -c "import json; print(','.join(sorted(json.load(open('$COMPAT_JSON')).keys())))" "$COMPAT_JSON")" >&2; exit 2
  fi
  IFS='|' read -r _REPL _KIMINA _TOOLCHAIN <<< "$MAP"
  if [[ -n "$_REPL" && "$REPL_COMMIT" == "7cd717a51e67c03a812db605c9a3478b3c1d6bce" ]]; then REPL_COMMIT="$_REPL"; fi
  if [[ -n "$_KIMINA" && "$KIMINA_COMMIT" == "fb2393de3461db35eda4c714e3fd21187e92ec90" ]]; then KIMINA_COMMIT="$_KIMINA"; fi
  if [[ -n "$_TOOLCHAIN" ]]; then LEAN_TOOLCHAIN="$_TOOLCHAIN"; fi
  echo "LEAN_VERSION=$LEAN_VERSION REPL_COMMIT=$REPL_COMMIT KIMINA_COMMIT=$KIMINA_COMMIT LEAN_TOOLCHAIN=$LEAN_TOOLCHAIN"
fi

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
(cd "$ROOT/repl" && git fetch --all && git checkout "$REPL_COMMIT" && cp lean-toolchain lean-toolchain.bak 2>/dev/null || true && echo "$LEAN_TOOLCHAIN" > lean-toolchain && (lake build || (git checkout -- lean-toolchain 2>/dev/null || true; echo "ERROR: repl build failed; restored lean-toolchain" >&2; exit 1)))

if [ ! -d "$ROOT/kimina" ]; then git clone https://github.com/Project-Numina/kimina-lean-server.git "$ROOT/kimina"; fi
(cd "$ROOT/kimina" && git fetch --all && git checkout "$KIMINA_COMMIT")

python3 -m venv "$ROOT/venv"
. "$ROOT/venv/bin/activate"
pip install -U pip
pip install -r "$ROOT/kimina/requirements.txt"
if [ -f "$(dirname "$0")/requirements.txt" ]; then pip install -r "$(dirname "$0")/requirements.txt"; fi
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

# Apply local patches (MANDATORY: fail if they don't apply cleanly)
PATCH_DIR="$(cd "$(dirname "$0")" && pwd)/patches"
cd "$ROOT/kimina"
for PATCH in "$PATCH_DIR"/kimina-oom-signal.patch "$PATCH_DIR"/kimina-health-endpoint.patch "$PATCH_DIR"/kimina-rss-watchdog.patch; do
# NOTE: patches/kimina-no-forced-mathlib-header.patch is a separate v1.1 upstream-PR candidate and is intentionally not applied by setup.sh.
  [ -f "$PATCH" ] || continue
  PNAME=$(basename "$PATCH")
  if git apply --check "$PATCH" 2>/dev/null; then
    git apply "$PATCH"
    echo "PATCH_APPLIED=$PNAME"
  elif git apply --reverse --check "$PATCH" 2>/dev/null; then
    echo "PATCH_ALREADY_APPLIED=$PNAME"
  else
    echo "ERROR: patch $PNAME does not apply cleanly to this Kimina commit. Pin KIMINA_COMMIT or update patch." >&2
    exit 3
  fi
done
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
  cleanup_verify() { kill "$(cat /tmp/kimina_verify.pid 2>/dev/null)" 2>/dev/null || true; }
  trap cleanup_verify EXIT
  READY=0
  for i in $(seq 1 120); do
    if curl -fsS http://127.0.0.1:8000/health 2>/dev/null | grep -q '"status"'; then echo READY; READY=1; break; fi
    sleep 2
  done
  if [ "$READY" != "1" ]; then echo 'SERVER_NOT_READY'; tail -40 /tmp/kimina_verify_server.log || true; exit 1; fi
  "$ROOT/venv/bin/python" "$(dirname "$0")/kimina_batch.py" --base http://127.0.0.1:8000 --input "$(dirname "$0")/test/smoke_corpus.jsonl" --out /tmp/smoke_out.jsonl --timeout 30 --batch-size 2 --max-retries 1
  python3 -c "import json; rows=[json.loads(l) for l in open('/tmp/smoke_out.jsonl')]; statuses=[r['status'] for r in rows]; bad=[s for s in statuses if s=='infra_error']; assert len(rows)>0; assert not bad, bad; assert 'ok' in statuses; print('VERIFY_OK rows=',len(rows),'statuses=',statuses)"
  kill "$(cat /tmp/kimina_verify.pid)" 2>/dev/null || true
fi
