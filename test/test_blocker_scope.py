import json, os, sys, tempfile, subprocess, threading
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
from http.server import BaseHTTPRequestHandler, HTTPServer
import kimina_batch as kb

# --- unit: classifier helpers ---
assert kb.effective_max_retries(1) == 1
assert kb.effective_max_retries(5) == 1, "capped at exactly one retry"
assert kb.effective_max_retries(0) == 0
assert kb.is_deterministic_record({"status": "elab_error", "likely_cause": "lean_error_message"})
assert kb.is_deterministic_record({"status": "module_not_found", "likely_cause": "missing_in_repo"})
assert kb.is_deterministic_record({"status": "sorry", "likely_cause": "sorry"})
assert kb.is_deterministic_record({"status": "unsafe_rejected", "likely_cause": "rejected_unsafe_token"})
assert kb.is_deterministic_record({"status": "aborted", "likely_cause": "early_abort"})
assert not kb.is_transient_record({"status": "elab_error", "likely_cause": "lean_error_message"})
assert kb.is_transient_record({"status": "timeout", "likely_cause": "timeout"})
assert kb.is_transient_record({"status": "oom", "likely_cause": "repl_killed_by_rlimit"})
assert kb.is_transient_record({"status": "infra_error", "likely_cause": "repl_crash_after_large_alloc_or_oom_signal"})
assert kb.is_transient_record({"status": "infra_error", "likely_cause": "http_500"})
assert kb.is_transient_record({"status": "infra_error", "likely_cause": "server_unreachable"})
assert kb.is_transient_record({"status": "infra_error", "likely_cause": "json_decode_fail_or_repl_died"})
assert not kb.is_transient_record({"status": "infra_error", "likely_cause": "input_load_error"})
print("ok classifier helpers")

# --- unit: hash normalization / mem parsing / rss threshold / recycle log ---
assert kb.content_hash_normalized("a\r\nb\r\n") == kb.content_hash_normalized("a\nb")
# per-line trailing spaces are significant (string literals): must differ (B2)
assert kb.content_hash_normalized("a  \nb") != kb.content_hash_normalized("a\nb")
assert kb.content_hash_normalized("a\nb  \n\n") == kb.content_hash_normalized("a\nb")
assert kb.content_hash_normalized("a\nb") != kb.content_hash_normalized("a\nc")
assert kb.parse_mem_mb("8G") == 8192
assert kb.parse_mem_mb("512M") == 512
assert kb.parse_mem_mb(12) == 12288
try:
    kb.parse_mem_mb("12"); raise AssertionError("bare numeric string must raise")
except ValueError:
    pass
assert kb.rss_exceeds(9000, 8192) is True
assert kb.rss_exceeds(1000, 8192) is False
tmp0 = tempfile.mkdtemp()
logp = os.path.join(tmp0, "test", "recycle.log")
kb._append_recycle_log(logp, {"event": "recycle", "rss_mb": 9000})
logged = [json.loads(l) for l in open(logp)]
assert logged and logged[0]["event"] == "recycle" and "ts" in logged[0]
print("ok hash/mem/rss/recycle-log helpers")

# --- patches carry the watchdog + no-forced-Mathlib logic ---
root = os.path.dirname(os.path.dirname(__file__))
watchdog_patch = open(os.path.join(root, "patches", "kimina-rss-watchdog.patch")).read()
assert "KIMINA_RSS_WATCHDOG" in watchdog_patch
assert "test/recycle.log" in watchdog_patch
assert "_rss_watchdog_fraction" in watchdog_patch
split_patch = open(os.path.join(root, "patches", "kimina-no-forced-mathlib-header.patch")).read()
assert "has_mathlib" in split_patch and 'result_header.append("import Mathlib")' in split_patch
print("ok patch contents")

COUNTS = {}
class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        pass
    def do_GET(self):
        out = json.dumps({'status': 'ok'}).encode()
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length', str(len(out)))
        self.end_headers()
        self.wfile.write(out)
    def do_POST(self):
        n = int(self.headers.get('Content-Length','0'))
        body = json.loads(self.rfile.read(n))
        results = []
        for sn in body.get('snippets') or []:
            code = sn.get('code') or ''
            sid = sn.get('id')
            for marker in ("ELABMARK", "SORRYMARK", "FLAKEOK", "FLAKEOK2", "FLAKEBAD"):
                if marker in code:
                    COUNTS[marker] = COUNTS.get(marker, 0) + 1
            if "ELABMARK" in code:
                r = {'id': sid, 'time': 0.01, 'response': {'env': 1, 'messages': [{'severity': 'error', 'data': 'unknown constant foo'}]}}
            elif "SORRYMARK" in code:
                r = {'id': sid, 'time': 0.01, 'response': {'env': 1, 'messages': [], 'sorries': [{'goal': 'True'}]}}
            elif "FLAKEOK2" in code and COUNTS.get("FLAKEOK2", 0) == 1:
                r = {'id': sid, 'time': 0.01, 'error': 'REPL process produced no output (exit=-9); possible OOM/RLIMIT_AS or crash', 'response': None}
            elif "FLAKEOK" in code and COUNTS.get("FLAKEOK", 0) == 1:
                r = {'id': sid, 'time': 0.01, 'error': 'REPL process produced no output (exit=-9); possible OOM/RLIMIT_AS or crash', 'response': None}
            elif "FLAKEBAD" in code:
                r = {'id': sid, 'time': 0.01, 'error': 'REPL process produced no output (exit=None)', 'response': None}
            else:
                r = {'id': sid, 'time': 0.01, 'response': {'env': 1, 'messages': []}}
            results.append(r)
        out = json.dumps({'results': results}).encode()
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length', str(len(out)))
        self.end_headers()
        self.wfile.write(out)

srv = HTTPServer(('127.0.0.1', 0), H)
port = srv.server_port
threading.Thread(target=srv.serve_forever, daemon=True).start()
base = f'http://127.0.0.1:{port}'
BIN = [sys.executable, os.path.join(root, 'kimina_batch.py')]

def run_batch(rows, extra=None):
    tmp = tempfile.mkdtemp()
    inp = os.path.join(tmp, 'in.jsonl'); outp = os.path.join(tmp, 'out.jsonl')
    with open(inp, 'w') as f:
        for r in rows: f.write(json.dumps(r) + '\n')
    cmd = BIN + ['--base', base, '--input', inp, '--out', outp, '--batch-size', '1', '--no-rss'] + (extra or [])
    p = subprocess.run(cmd, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    recs = [json.loads(l) for l in open(outp)]
    summary = json.loads(p.stderr.strip().splitlines()[-1])
    return recs, summary

# --- integration: deterministic no-retry, transient exactly one retry ---
rows = [
    {'id': 'elab1', 'code': 'theorem a : True := by ELABMARK'},
    {'id': 'sorry1', 'code': 'theorem b : True := by SORRYMARK'},
    {'id': 'ok1', 'code': 'theorem c : True := by trivial'},
    {'id': 'flakyok', 'code': 'theorem d : True := by FLAKEOK'},
    {'id': 'flakybad', 'code': 'theorem e : True := by FLAKEBAD'},
    {'id': 'dup_a', 'code': 'theorem dup : True := by trivial'},
    {'id': 'dup_b', 'code': 'theorem dup : True := by trivial  \r\n'},
]
recs, summary = run_batch(rows)
by = {r['id']: r for r in recs}
# deterministic: exactly one attempt, no recovery, server saw it once
for i in ('elab1', 'sorry1', 'ok1'):
    assert by[i]['attempts'] == 1, (i, by[i])
    assert by[i]['recovered'] is False, i
assert by['elab1']['status'] == 'elab_error'
assert by['sorry1']['status'] == 'sorry'
assert by['ok1']['status'] == 'ok'
assert COUNTS.get('ELABMARK', 0) == 1, COUNTS
assert COUNTS.get('SORRYMARK', 0) == 1, COUNTS
assert 'failure' not in str(by)
# transient: exactly one retry (attempts == 2)
assert by['flakyok']['attempts'] == 2 and by['flakyok']['status'] == 'ok' and by['flakyok']['recovered'] is True, by['flakyok']
assert by['flakybad']['attempts'] == 2 and by['flakybad']['status'] == 'infra_error' and by['flakybad']['recovered'] is False, by['flakybad']
assert COUNTS.get('FLAKEOK', 0) == 2 and COUNTS.get('FLAKEBAD', 0) == 2, COUNTS
# no deterministic (non-retry-origin) record exceeds one attempt
for r in recs:
    if r['id'] in ('elab1', 'sorry1'):
        assert r['attempts'] <= 1, r
print("ok deterministic/transient retry integration")

# --- integration: dedupe default on ---
assert 'dup_b' not in by, by.keys()
assert by['dup_a'].get('duplicates') == ['dup_b'], by['dup_a']
assert by['dup_a'].get('content_hash'), by['dup_a']
assert summary['raw_count'] == 7 and summary['deduped_count'] == 1 and summary['unique_count'] == 6, summary
assert summary['dedupe']['raw'] == 7 and summary['dedupe']['deduped'] == 1
assert 'bounded below by the largest single-file time' in summary['tail_ceiling_note'], summary['tail_ceiling_note']
assert summary['speedup_ceiling'] is not None
assert summary['speedup_ceiling'] <= 1.0, summary  # capped at W=batch_size=1, body_ms only (B5)
assert summary['max_file_s'] is not None and summary['max_file_s'] < 0.5, summary  # not inflated by queue_ms
print("ok dedupe default + summary counts + tail ceiling")

# --- integration: --no-dedupe dispatches duplicates separately ---
recs2, summary2 = run_batch(rows[5:], extra=['--no-dedupe'])
assert len(recs2) == 2 and summary2['deduped_count'] == 0 and summary2['raw_count'] == 2
print("ok --no-dedupe")

# --- integration: within header group ascending line count (largest last) ---
rows3 = [
    {'id': 'big', 'code': 'import Foo\n\ntheorem t1 : True := by trivial\ntheorem t2 : True := by trivial\ntheorem t3 : True := by trivial'},
    {'id': 'small', 'code': 'import Foo\ntheorem t : True := by trivial'},
    {'id': 'mid', 'code': 'import Foo\n\ntheorem t : True := by trivial'},
]
recs3, _ = run_batch(rows3)
order = [r['id'] for r in recs3]
assert order == ['small', 'mid', 'big'], order
print("ok within-group largest-last ordering")

# --- integration: explicit --order wins over header grouping (B6) ---
rows4 = [
    {'id': 'low', 'priority': 0, 'code': 'import Foo\ntheorem low : True := by trivial'},
    {'id': 'high', 'priority': 9, 'code': 'import Foo\ntheorem high : True := by trivial'},
]
recs4, _ = run_batch(rows4, extra=['--order', 'priority'])
assert [r['id'] for r in recs4] == ['high', 'low'], recs4
print("ok explicit order beats grouping")

# --- integration:serial runner sorry detection via fake lake (B3) ---
tmps = tempfile.mkdtemp()
fakebin = os.path.join(tmps, 'bin'); os.makedirs(fakebin)
fake_lake = os.path.join(fakebin, 'lake')
with open(fake_lake, 'w') as f:
    f.write('#!/bin/sh\nfor last; do :; done\nif grep -q ADMITCODE "$last" 2>/dev/null; then echo "declaration uses \'sorry\'" >&2; fi\nexit 0\n')
os.chmod(fake_lake, 0o755)
projdir = os.path.join(tmps, 'proj'); os.makedirs(projdir)
inps = os.path.join(tmps, 'in.jsonl'); outs = os.path.join(tmps, 'out.jsonl')
with open(inps, 'w') as f:
    f.write(json.dumps({'id': 'sadmit', 'code': 'theorem t : True := by trivial -- ADMITCODE'}) + '\n')
    f.write(json.dumps({'id': 'sok', 'code': 'theorem t : True := by trivial'}) + '\n')
env2 = dict(os.environ); env2['PATH'] = fakebin + os.pathsep + env2.get('PATH', '')
ps = subprocess.run(BIN + ['serial', '--input', inps, '--out', outs, '--project-dir', projdir], capture_output=True, text=True, env=env2)
assert ps.returncode == 0, ps.stderr
srecs = {json.loads(l)['id']: json.loads(l) for l in open(outs)}
assert srecs['sadmit']['status'] == 'sorry', srecs
assert srecs['sok']['status'] == 'ok', srecs
print("ok serial sorry-via-output detection")

# --- integration: wrapper RSS watchdog recycle between batches (B8) ---
tmpw = tempfile.mkdtemp()
fake_repl = os.path.join(tmpw, 'repl')
with open(fake_repl, 'w') as f:
    f.write('#!/usr/bin/env python3\nimport time\ntime.sleep(25)\n')
os.chmod(fake_repl, 0o755)
proc = subprocess.Popen([fake_repl, '25'])
try:
    assert proc.pid in kb._repl_pids(fake_repl), kb._repl_pids(fake_repl)
    rss_kb = kb._read_vmrss_kb(proc.pid)
    assert rss_kb, proc.pid
    budget_mb = max(1, int(rss_kb / 1024) // 2)
    marker = os.path.join(tmpw, 'restarted.txt')
    recycle_log = os.path.join(tmpw, 'test', 'recycle.log')
    recs_w, summary_w = run_batch(
        [{'id': 'w1', 'code': 'theorem w : True := by trivial'}],
        extra=['--server-restart-cmd', f'touch {marker}', '--repl-exe', fake_repl,
               '--per-repl-budget', f'{budget_mb}M', '--recycle-log', recycle_log])
    assert os.path.exists(marker), summary_w
    assert summary_w['recycle_count'] >= 1, summary_w
    logged = [json.loads(l) for l in open(recycle_log)]
    assert any(e.get('event') == 'recycle' for e in logged), logged
    assert recs_w[0]['status'] == 'ok', recs_w
finally:
    proc.terminate()
    try: proc.wait(timeout=5)
    except Exception: proc.kill()
print("ok wrapper RSS watchdog recycle + log")

# --- integration: transient retry inside a multi-item batch (batch-size 8) ---
tmpm = tempfile.mkdtemp()
inpm = os.path.join(tmpm, 'in.jsonl'); outm = os.path.join(tmpm, 'out.jsonl')
with open(inpm, 'w') as f:
    f.write(json.dumps({'id': 'mflaky', 'code': 'theorem mf : True := by FLAKEOK2'}) + '\n')
    f.write(json.dumps({'id': 'mok', 'code': 'theorem mok : True := by trivial'}) + '\n')
pm = subprocess.run(BIN + ['--base', base, '--input', inpm, '--out', outm, '--batch-size', '8', '--no-rss'], capture_output=True, text=True)
assert pm.returncode == 0, pm.stderr
mby = {r['id']: r for r in [json.loads(l) for l in open(outm)]}
assert mby['mflaky']['attempts'] == 2 and mby['mflaky']['status'] == 'ok' and mby['mflaky']['recovered'] is True, mby['mflaky']
assert mby['mok']['attempts'] == 1 and mby['mok']['status'] == 'ok', mby['mok']
assert COUNTS.get('FLAKEOK2', 0) == 2, COUNTS
print("ok multi-item batch transient retry")

# --- integration: all-failed fallback attempts == 2 (batch + per-item) ---
tmpa = tempfile.mkdtemp()
inpa = os.path.join(tmpa, 'in.jsonl'); outa = os.path.join(tmpa, 'out.jsonl')
with open(inpa, 'w') as f:
    f.write(json.dumps({'id': 'a1', 'code': 'theorem a1 : True := by trivial'}) + '\n')
    f.write(json.dumps({'id': 'a2', 'code': 'theorem a2 : True := by trivial'}) + '\n')
pa = subprocess.run(BIN + ['--base', 'http://127.0.0.1:9', '--input', inpa, '--out', outa, '--batch-size', '8', '--timeout', '2', '--no-rss'], capture_output=True, text=True)
assert pa.returncode == 0, pa.stderr
arecs = [json.loads(l) for l in open(outa)]
assert len(arecs) == 2 and all(r['status'] == 'infra_error' for r in arecs), arecs
assert all(r['attempts'] == 2 for r in arecs), arecs
print("ok all-failed fallback attempts==2")

print('ALL BLOCKER-SCOPE TESTS PASS')
srv.shutdown()
