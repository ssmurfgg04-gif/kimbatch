#!/usr/bin/env bash
# Phase 3 driver: warm-up pass, timed parallel (workers 4 headline, optional 8),
# serial baseline, analysis. Run from anywhere; paths are absolute.
set -u
BENCH="$(cd "$(dirname "$0")" && pwd)"
REPO="/tmp/opencode/kimbatch-check"
ENVDIR="$REPO/.kimina-batchcheck-env"
VPY="$ENVDIR/venv/bin/python"
export PATH="$HOME/.elan/bin:$PATH"
RUN_W8="${RUN_W8:-0}"
export KIMINA_OOM_PATCH=1
SERVER_PID=""

start_server() {
  local n="$1"
  stop_server
  fuser -k 8000/tcp 2>/dev/null || true
  sleep 1
  echo "starting kimina server max_repls=$n ..." 
  (
    cd "$ENVDIR/kimina" || exit 1
    LEAN_SERVER_REPL_PATH="$ENVDIR/repl/.lake/build/bin/repl" \
    LEAN_SERVER_PROJECT_DIR="/home/ryioshi/kimbatch-bench/openai-math/lean" \
    LEAN_SERVER_MAX_REPLS="$n" \
    LEAN_SERVER_MAX_REPL_MEM=24G \
    LEAN_SERVER_MAX_WAIT=600 \
    LEAN_SERVER_LOG_LEVEL=ERROR \
    LEAN_SERVER_ENVIRONMENT=prod \
    LEAN_SERVER_DATABASE_URL= \
    KIMINA_OOM_PATCH=1 \
    nohup "$VPY" -m server > "$BENCH/kimina_server.log" 2>&1 &
    echo $! > "$BENCH/kimina_server.pid"
  )
  SERVER_PID="$(cat "$BENCH/kimina_server.pid")"
  for i in $(seq 1 120); do
    if curl -s http://127.0.0.1:8000/health >/dev/null 2>&1; then
      echo "server healthy pid=$SERVER_PID after ${i} tries"
      return 0
    fi
    sleep 5
  done
  echo "SERVER_NOT_READY" >&2
  tail -40 "$BENCH/kimina_server.log" >&2 || true
  return 1
}

stop_server() {
  if [ -n "$SERVER_PID" ]; then
    kill "$SERVER_PID" 2>/dev/null || true
    SERVER_PID=""
  elif [ -f "$BENCH/kimina_server.pid" ]; then
    kill "$(cat "$BENCH/kimina_server.pid")" 2>/dev/null || true
  fi
  sleep 2
}

run_batch() {
  local workers="$1" out="$2" wallfile="$3" log="$4"
  local start end
  start="$(date +%s.%N)"
  "$VPY" "$REPO/kimina_batch.py" --base http://127.0.0.1:8000 \
    --input "$BENCH/${SAMPLE_JSONL:-sample.jsonl}" --out "$BENCH/$out" \
    --timeout 600 --workers "$workers" --order fifo --max-retries 1 \
    > "$BENCH/$log" 2>&1
  local rc=$?
  end="$(date +%s.%N)"
  python3 -c "print(round($end-$start,3))" > "$BENCH/$wallfile"
  echo "batch workers=$workers out=$out rc=$rc wall=$(cat "$BENCH/$wallfile")s"
}

start_server 4 || exit 1
echo "=== warm-up pass (untimed) ==="
run_batch 4 warmup_results.jsonl warmup_wall.txt warmup.log
echo "=== timed parallel workers=4 ==="
run_batch 4 parallel_results.jsonl parallel_wall.txt parallel.log

if [ "$RUN_W8" = "1" ]; then
  start_server 8 || exit 1
  echo "=== timed parallel workers=8 (optional) ==="
  run_batch 8 parallel_results_w8.jsonl parallel_wall_w8.txt parallel_w8.log
fi

stop_server
echo "=== serial baseline ==="
python3 "$BENCH/serial_runner.py" > "$BENCH/serial.log" 2>&1
echo "serial rc=$?"
echo "=== analysis ==="
python3 "$BENCH/analysis.py" > "$BENCH/analysis.log" 2>&1
echo "analysis rc=$?"
echo "PHASE3_DONE"
