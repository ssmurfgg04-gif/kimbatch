import json, os, sys, tempfile, subprocess, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

class H(BaseHTTPRequestHandler):
    counter = 0
    def log_message(self, fmt, *a):
        pass
    def do_POST(self):
        n = int(self.headers.get('Content-Length','0'))
        body = json.loads(self.rfile.read(n))
        sns = body.get('snippets') or []
        H.counter += 1
        results = []
        for sn in sns:
            sid = sn.get('id')
            # first attempt: simulate REPL no-output death (ambiguous -> infra_error, suspect cause)
            if H.counter == 1:
                results.append({'id': sid, 'error': 'REPL process produced no output (exit=-9)', 'response': None})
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
tmp = tempfile.mkdtemp()
inp = os.path.join(tmp, 'in.jsonl')
outp = os.path.join(tmp, 'out.jsonl')
with open(inp,'w') as f:
    f.write(json.dumps({'id':'r1','code':'theorem t : True := by trivial'})+'\n')
cmd = [sys.executable, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'kimina_batch.py'),
       '--base', base, '--input', inp, '--out', outp, '--batch-size', '1', '--max-retries', '1', '--no-rss']
p = subprocess.run(cmd, capture_output=True, text=True)
assert p.returncode == 0, p.stderr
rows = [json.loads(l) for l in open(outp)]
assert len(rows)==1
r = rows[0]
assert r['status'] == 'ok'
assert r['recovered'] == True
assert r['attempts'] == 2
print('ALL RETRY TESTS PASS')
srv.shutdown()
