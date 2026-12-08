import json, os, sys, tempfile, subprocess, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a):
        pass
    def do_POST(self):
        n = int(self.headers.get('Content-Length','0'))
        body = json.loads(self.rfile.read(n))
        sns = body.get('snippets') or []
        results = []
        for sn in sns:
            code = sn.get('code','')
            sid = sn.get('id')
            # simulate behaviors by marker in code
            if '[[REPL_ERROR]]' in code:
                results.append({'id': sid, 'response': {'message': 'Unknown environment.'}})
            elif '[[MISSING_RESP]]' in code:
                results.append({'id': sid})
            elif '[[SORRY]]' in code:
                results.append({'id': sid, 'response': {'env': 1, 'messages':[{'severity':'warning','data':'uses sorry'}], 'sorries':[{'goal':'True'}]}})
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

def run_server():
    srv = HTTPServer(('127.0.0.1',0), H)
    port = srv.server_port
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port

def main():
    srv, port = run_server()
    base = f'http://127.0.0.1:{port}'
    tmp = tempfile.mkdtemp()
    inp = os.path.join(tmp, 'in.jsonl')
    outp = os.path.join(tmp, 'out.jsonl')
    rows = [
        {'id':'ok1','code':'theorem t : True := by trivial'},
        {'id':'dup','code':'theorem a : True := by trivial'},
        {'id':'dup','code':'[[ERR]]'},
        {'id':'empty','code':''},
        {'id':'repl_err','code':'[[REPL_ERROR]]'},
        {'id':'missing','code':'[[MISSING_RESP]]'},
        {'id':'sorry1','code':'[[SORRY]]'},
        {'id':'badprio','code':'theorem t2 : True := by trivial','priority':'x'},
        'not-an-object',
        {'noid':'x','code':'theorem t3 : True := by trivial'},
    ]
    with open(inp,'w') as f:
        for r in rows:
            if isinstance(r,str):
                f.write(r+'\n')
            else:
                f.write(json.dumps(r)+'\n')
    cmd = [sys.executable, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'kimina_batch.py'),
           '--base', base, '--input', inp, '--out', outp, '--batch-size', '8', '--max-retries', '0', '--no-rss']
    p = subprocess.run(cmd, capture_output=True, text=True)
    assert p.returncode == 0, p.stderr
    got = [json.loads(l) for l in open(outp)]
    byid = {}
    for r in got:
        byid.setdefault(r['id'], []).append(r)
    # ok1
    assert byid['ok1'][0]['status'] == 'ok'
    # duplicate: two records, neither silently merged; duplicate is rejected safely
    dup = byid['dup']
    assert len(dup) == 2
    statuses = {r['status'] for r in dup}
    # one is checked (ok), the other is rejected as duplicate_id input error
    assert 'ok' in statuses
    assert any(r.get('likely_cause') == 'input_load_error' and 'duplicate' in str(r.get('error','')) for r in dup)
    # empty code -> input_load_error, not ok
    assert byid['empty'][0]['status'] == 'infra_error'
    assert byid['empty'][0]['likely_cause'] == 'input_load_error'
    # repl error shape must not be ok
    assert byid['repl_err'][0]['status'] == 'infra_error'
    assert byid['repl_err'][0]['likely_cause'] == 'repl_error_message'
    # missing response must not be ok
    assert byid['missing'][0]['status'] == 'infra_error'
    # sorry
    assert byid['sorry1'][0]['status'] == 'sorry'
    # bad priority -> input_load_error
    assert byid['badprio'][0]['status'] == 'infra_error'
    assert byid['badprio'][0]['likely_cause'] == 'input_load_error'
    # non-object/invalid-json line -> infra_error input_load_error
    bad = [r for r in got if r.get('likely_cause') == 'input_load_error' and (str(r['id']).startswith('bad_item_') or str(r['id']).startswith('bad_json_line_'))]
    assert len(bad) >= 1
    # noid row got assigned an id and was checked (ok)
    assert any(r['status']=='ok' and r['id'] not in ('ok1','dup') for r in got)
    print('ALL OFFLINE WRAPPER TESTS PASS')
    srv.shutdown()

if __name__ == '__main__':
    main()
