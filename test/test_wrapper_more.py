import json, os, sys, tempfile, subprocess, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a): pass
    def do_POST(self):
        n = int(self.headers.get('Content-Length','0'))
        body = json.loads(self.rfile.read(n))
        sns = body.get('snippets') or []
        results = []
        for sn in sns:
            code = sn.get('code','')
            sid = sn.get('id')
            if '[[BAD_MSGS]]' in code:
                # malformed messages shape
                results.append({'id': sid, 'response': {'env': 0, 'messages': ['not-a-dict'], 'sorries': []}})
            elif '[[LIST_RESP]]' in code:
                results.append({'id': sid, 'response': ['oops']})
            elif '[[NULL_RESP]]' in code:
                results.append({'id': sid, 'response': None})
            elif '[[ERR]]' in code:
                results.append({'id': sid, 'response': {'env': 0, 'messages':[{'severity':'error','data':'unknown identifier x'}], 'sorries': []}})
            else:
                results.append({'id': sid, 'response': {'env': 1, 'messages': []}})
        out = json.dumps({'results': results}).encode()
        self.send_response(200)
        self.send_header('Content-Type','application/json')
        self.send_header('Content-Length', str(len(out)))
        self.end_headers()
        self.wfile.write(out)

srv = HTTPServer(('127.0.0.1',0), H)
port = srv.server_port
t = threading.Thread(target=srv.serve_forever, daemon=True)
t.start()
base = f'http://127.0.0.1:{port}'
BIN = [sys.executable, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'kimina_batch.py')]

def run(inp_rows, extra=None):
    tmp = tempfile.mkdtemp()
    inp = os.path.join(tmp,'in.jsonl'); outp=os.path.join(tmp,'out.jsonl')
    with open(inp,'w') as f:
        for r in inp_rows:
            f.write((r if isinstance(r,str) else json.dumps(r)) + '\n')
    cmd = BIN + ['--base', base, '--input', inp, '--out', outp, '--batch-size', '8', '--max-retries','0','--no-rss'] + (extra or [])
    p = subprocess.run(cmd, capture_output=True, text=True)
    rows=[json.loads(l) for l in open(outp)] if os.path.exists(outp) and os.path.getsize(outp)>0 else []
    summary = None
    for line in (p.stderr or '').splitlines():
        line=line.strip()
        if line.startswith('{'):
            try: summary=json.loads(line)
            except: pass
    return p, rows, summary

# 1) early-abort record completeness: no drop of validated records
p, rows, summary = run([
    {'id':'good1','code':'theorem t : True := by trivial'},
    {'id':'bad','code':''},
    {'id':'good2','code':'theorem t2 : True := by trivial'},
], ['--early-abort'])
assert p.returncode == 0, p.stderr
ids=[r['id'] for r in rows]
assert len(rows)==3, rows
assert ids==['good1','bad','good2'] or set(ids)=={'good1','bad','good2'}
by={r['id']:r for r in rows}
assert by['bad']['status']=='infra_error'
assert by['good2']['status']=='aborted'
# good1 was validated before bad; it must NOT be silently dropped (either checked or aborted, but present)
assert 'good1' in by
assert sum(summary['counts'].values()) == summary['total'] == 3
print('ok early-abort completeness')

# 2) malformed server responses do not crash; produce non-ok records
p, rows, summary = run([
    {'id':'badmsgs','code':'[[BAD_MSGS]]'},
    {'id':'listresp','code':'[[LIST_RESP]]'},
    {'id':'nullresp','code':'[[NULL_RESP]]'},
    {'id':'okafter','code':'theorem t : True := by trivial'},
])
assert p.returncode == 0, p.stderr
assert len(rows)==4
by={r['id']:r for r in rows}
assert by['badmsgs']['status'] != 'ok'
assert by['listresp']['status'] == 'infra_error'
assert by['nullresp']['status'] == 'infra_error'
assert by['okafter']['status'] == 'ok'
print('ok malformed-response robustness')

# 3) budget-exceeded marks aborted summary consistently
p, rows, summary = run([
    {'id':'a','code':'theorem t : True := by trivial'},
], ['--global-wall-secs','0'])
assert p.returncode==0
assert len(rows)==1
assert rows[0]['status']=='budget_exceeded'
assert summary['aborted'] is True
assert summary['abort_reason']=='budget_exceeded'
print('ok budget summary')

print('ALL EXTRA TESTS PASS')
srv.shutdown()
