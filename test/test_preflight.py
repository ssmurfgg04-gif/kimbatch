import json, os, sys, tempfile, subprocess, pathlib

BIN = [sys.executable, os.path.join(os.path.dirname(os.path.dirname(__file__)), 'kimina_batch.py')]

def write(p, content=''):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    pathlib.Path(p).write_text(content)

# fake project
tmp = tempfile.mkdtemp()
proj = os.path.join(tmp, 'proj')
# resolvable module: has olean
write(os.path.join(proj, '.lake/build/lib/lean/Foo/Bar.olean'), 'olean')
# missing_in_repo: has .lean source but no olean
write(os.path.join(proj, 'MyPkg/Missing.lean'), 'def x := 1')
# missing_external: neither

# build inputs
inp = os.path.join(tmp, 'in.jsonl')
rows = []
# 20 resolvable
for i in range(20):
    rows.append({'id': f'ok{i}', 'code': 'import Foo.Bar\n\ntheorem t : True := by trivial'})
# 20 missing_in_repo
for i in range(20):
    rows.append({'id': f'miss{i}', 'code': 'import MyPkg.Missing\n\ntheorem t : True := by trivial'})
# 1 missing_external
rows.append({'id':'ext1','code':'import NoSuch.Module\n theorem t:True:=by trivial'})
with open(inp,'w') as f:
    for r in rows: f.write(json.dumps(r)+'\n')

# run with --on-missing skip, no server needed for preflight-skip records? they should be emitted before dispatch
outp = os.path.join(tmp,'out.jsonl')
# use a dead base so if it tries to dispatch resolvable ones it will fail fast; but we want to ensure missing ones skipped
# so run with only missing rows in a separate test
inp2 = os.path.join(tmp,'in2.jsonl')
with open(inp2,'w') as f:
    for r in rows[20:]: f.write(json.dumps(r)+'\n')
out2 = os.path.join(tmp,'out2.jsonl')
cmd = BIN + ['--base','http://127.0.0.1:9','--input',inp2,'--out',out2,'--project-dir',proj,'--on-missing','skip','--no-rss','--max-retries','0','--no-dedupe']
p = subprocess.run(cmd, capture_output=True, text=True)
assert p.returncode == 0, (p.returncode, p.stderr, p.stdout)
recs=[json.loads(l) for l in open(out2)]
assert len(recs)==21
by={r['id']:r for r in recs}
for i in range(20):
    r=by[f'miss{i}']
    assert r['status']=='module_not_found'
    assert r['likely_cause']=='missing_in_repo'
    assert 'MyPkg.Missing' in (r.get('error') or '')
    assert r['attempts']==1
    assert r['recovered'] is False
r=by['ext1']
assert r['status']=='module_not_found'
assert r['likely_cause']=='missing_external'
assert 'NoSuch.Module' in (r.get('error') or '')
print('ok preflight skip/missing classification')

# preflight report exists
report_path = out2 + '.preflight.json'
report = json.loads(open(report_path).read())
assert report['resolvable']==0
assert report['missing_in_repo']==20
assert report['missing_external']==1
classes = {it['id']:it['class'] for it in report['items']}
assert classes['miss0']=='missing_in_repo'
assert classes['ext1']=='missing_external'
print('ok preflight report')

# fail mode
out3 = os.path.join(tmp,'out3.jsonl')
cmd = BIN + ['--base','http://127.0.0.1:9','--input',inp2,'--out',out3,'--project-dir',proj,'--on-missing','fail','--no-rss']
p = subprocess.run(cmd, capture_output=True, text=True)
assert p.returncode == 2
msg = json.loads(p.stderr.strip().splitlines()[-1])
assert msg['error']=='preflight_missing_imports'
assert msg['missing_in_repo']==20
assert msg['missing_external']==1
print('ok preflight fail mode')

# resolvable files not misclassified (Class A style): import exists as olean
inp4 = os.path.join(tmp,'in4.jsonl')
with open(inp4,'w') as f:
    for r in rows[:20]: f.write(json.dumps(r)+'\n')
out4 = os.path.join(tmp,'out4.jsonl')
# should attempt dispatch (and fail to connect) - but NOT be marked module_not_found
cmd = BIN + ['--base','http://127.0.0.1:9','--input',inp4,'--out',out4,'--project-dir',proj,'--on-missing','skip','--no-rss','--max-retries','0','--no-dedupe']
p = subprocess.run(cmd, capture_output=True, text=True)
recs=[json.loads(l) for l in open(out4)]
assert len(recs)==20
assert all(r['status']!='module_not_found' for r in recs)
assert all(r['status']=='infra_error' for r in recs)  # dead server, but classified as resolvable preflight
report4 = json.loads(open(out4+'.preflight.json').read())
assert report4['resolvable']==20
assert report4['missing_in_repo']==0
assert report4['missing_external']==0
print('ok resolvable not misclassified')

print('ALL PREFLIGHT TESTS PASS')
