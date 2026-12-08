import json, os, sys, tempfile, subprocess, threading
from http.server import BaseHTTPRequestHandler, HTTPServer

class H(BaseHTTPRequestHandler):
    def log_message(self, fmt, *a): pass
    def do_POST(self):
        n = int(self.headers.get('Content-Length','0'))
        body = json.loads(self.rfile.read(n))
        sns = body.get('snippets') or []
        # Simulate poison: a batch containing POISON causes transport/server failure (500)
        if len(sns) > 1 and any('POISON' in (s.get('code') or '') for s in sns):
            self.send_response(500)
            out = b'boom'
            self.send_header('Content-Type','text/plain')
            self.send_header('Content-Length', str(len(out)))
            self.end_headers()
            self.wfile.write(out)
            return
        results = []
        for sn in sns:
            sid = sn.get('id')
            code = sn.get('code') or ''
            if 'POISON' in code:
                # single-item poison still fails
                self.send_response(500)
                out = b'boom'
                self.send_header('Content-Type','text/plain')
                self.send_header('Content-Length', str(len(out)))
                self.end_headers()
                self.wfile.write(out)
                return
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

tmp = tempfile.mkdtemp()
inp = os.path.join(tmp,'in.jsonl'); outp=os.path.join(tmp,'out.jsonl')
rows = [
    {'id':'g1','code':'theorem t : True := by trivial'},
    {'id':'bad','code':'POISON'},
    {'id':'g2','code':'theorem t2 : True := by trivial'},
    {'id':'g3','code':'theorem t3 : True := by trivial'},
]
with open(inp,'w') as f:
    for r in rows: f.write(json.dumps(r)+'\n')
cmd = BIN + ['--base', base, '--input', inp, '--out', outp, '--batch-size', '8','--no-rss']
p = subprocess.run(cmd, capture_output=True, text=True)
assert p.returncode == 0, p.stderr
recs=[json.loads(l) for l in open(outp)]
by={r['id']:r for r in recs}
assert len(recs)==4
assert by['g1']['status']=='ok'
assert by['g2']['status']=='ok'
assert by['g3']['status']=='ok'
assert by['bad']['status']=='infra_error'
assert by['bad']['attempts'] == 2  # batch transport attempt + per-item fallback (the one retry), capped at 2
assert by['g1']['attempts'] == 1 and by['g1']['recovered'] is False  # first completed check is the fallback
print('ALL POISON ISOLATION TESTS PASS')
srv.shutdown()
