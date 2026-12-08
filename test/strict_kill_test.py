import argparse, json, os, signal, subprocess, time, urllib.request, threading, pathlib, sys

REPL_EXE = 'repl'

def post(base, payload, timeout=180):
    req=urllib.request.Request(base.rstrip('/')+'/api/check',data=json.dumps(payload).encode(),headers={'Content-Type':'application/json'})
    try:
        with urllib.request.urlopen(req,timeout=timeout) as r:
            return {'ok':True,'http':200,'data':json.loads(r.read())}
    except urllib.error.HTTPError as e:
        body=''
        try: body=e.read().decode()[:4000]
        except: pass
        return {'ok':False,'http':e.code,'error':str(e),'body':body}
    except Exception as e:
        return {'ok':False,'http':None,'error':str(e),'body':''}

def actual_repl_pids():
    out = subprocess.run(['ps','-eo','pid,args'], capture_output=True, text=True).stdout
    pids=[]
    for line in out.splitlines():
        line=line.strip()
        if not line or line.startswith('PID'): continue
        parts=line.split(None,1)
        if len(parts)<2: continue
        pid, cmd = int(parts[0]), parts[1].strip()
        if cmd == REPL_EXE:
            pids.append(pid)
    return pids

def verify_pid(pid):
    exe = os.readlink(f'/proc/{pid}/exe')
    cmdline = pathlib.Path(f'/proc/{pid}/cmdline').read_bytes().replace(b'\x00',b' ').decode(errors='ignore').strip()
    ok = (exe == REPL_EXE and cmdline == REPL_EXE)
    return ok, exe, cmdline

def classify_result(r):
    err=r.get('error')
    payload=r.get('response') or {}
    msgs=payload.get('messages',[])
    sorries=payload.get('sorries',[])
    has_error=any(m.get('severity')=='error' for m in msgs)
    has_sorry=len(sorries)>0 or any(m.get('severity')=='warning' and 'sorry' in (m.get('data') or '').lower() for m in msgs)
    if err:
        el=err.lower()
        if 'timed out' in el or 'timeout' in el: return 'timeout'
        if any(s in el for s in ('oom','out of memory','bad_alloc','cannot allocate memory','signal 9','likely oom','rlimit')): return 'oom'
        return 'infra_error'
    if has_error: return 'elab_error'
    if has_sorry: return 'sorry'
    return 'ok'

def main():
    global REPL_EXE
    ap=argparse.ArgumentParser()
    ap.add_argument('--base', default='http://127.0.0.1:8000')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--repl-exe', default=REPL_EXE)
    args=ap.parse_args()
    REPL_EXE=args.repl_exe
    base=args.base

    def log(*a): print(*a, flush=True)

    w=post(base, {'snippets':[{'id':'warm','code':'import Mathlib\n#check Nat'}],'timeout':120,'debug':True,'reuse':True}, timeout=180)
    log('WARMUP:', json.dumps(w)[:1200])
    assert w.get('ok') and w.get('http')==200, f"warmup failed: {w}"
    warm_r = w['data']['results'][0]
    warm_uuid = (warm_r.get('diagnostics') or {}).get('repl_uuid')
    log('warm_repl_uuid:', warm_uuid)
    assert warm_uuid, 'no repl_uuid in warmup (need debug=true)'

    pids = actual_repl_pids()
    log('actual_repl_pids:', pids)
    assert len(pids)==1, f"expected exactly 1 repl pid, got {pids}"
    pid=pids[0]
    ok, exe, cmd = verify_pid(pid)
    log(f'PID_GUARD pid={pid} verified={ok} exe={exe} cmd={cmd}')
    assert ok, f'PID verification failed: exe={exe} cmd={cmd}'

    results={}
    def run_batch(name,payload):
        results[name]=post(base,payload,timeout=180)

    slow = {'snippets':[{'id':'slow1','code':'import Mathlib\n#eval (IO.sleep 10000 : IO Unit)'}],'timeout':30,'debug':True,'reuse':True}
    t=threading.Thread(target=run_batch,args=('batch_a',slow))
    t.start()
    time.sleep(2)

    pids2 = actual_repl_pids()
    log('pre_kill_repl_pids:', pids2)
    assert pid in pids2, f'target pid {pid} not in current repl pids {pids2}'
    ok, exe, cmd = verify_pid(pid)
    log(f'PRE_KILL_GUARD pid={pid} verified={ok} exe={exe} cmd={cmd}')
    assert ok, 'pre-kill verification failed'
    if args.dry_run:
        log('DRY_RUN: would SIGKILL pid', pid, 'exe=', exe)
        t.join()
        log('DRY_RUN batch_a=', json.dumps(results.get('batch_a'))[:500])
        return

    log('ACTION=SIGKILL pid=', pid, 'exe=', exe)
    os.kill(pid, signal.SIGKILL)
    log('KILLED pid=', pid)
    t.join()

    a = results.get('batch_a')
    log('BATCH_A:', json.dumps(a)[:2500])
    assert a is not None
    assert a.get('http') == 200, f"expected HTTP 200 structured response, got {a.get('http')} body={a.get('body')[:300]}"
    assert a.get('ok') is True
    ar = a['data']['results']
    assert len(ar)==1
    r0=ar[0]
    st0=classify_result(r0)
    log('slow1 status=', st0, 'error=', (r0.get('error') or '')[:200], 'repl_uuid=', (r0.get('diagnostics') or {}).get('repl_uuid'))
    assert st0 in ('infra_error','oom','timeout'), f"expected structured error status, got {st0} full={r0}"
    assert r0.get('error'), 'FAIL: no error message'
    got_uuid = (r0.get('diagnostics') or {}).get('repl_uuid')
    if warm_uuid and got_uuid:
        norm = lambda s: s.replace('-','').lower()
        log('uuid_match=', norm(warm_uuid)==norm(got_uuid), 'warm=',warm_uuid,'got=',got_uuid)
        assert norm(warm_uuid)==norm(got_uuid), f'repl_uuid mismatch warm={warm_uuid} got={got_uuid}'

    b=post(base, {'snippets':[{'id':'after1','code':'import Mathlib\nexample : 2+2=4 := by norm_num'},{'id':'after2','code':'import Mathlib\ntheorem s : True := by sorry'}],'timeout':120,'debug':True,'reuse':True}, timeout=180)
    log('BATCH_B:', json.dumps(b)[:2500])
    assert b.get('ok') and b.get('http')==200, f'post-kill batch failed: {b}'
    br=b['data']['results']
    assert len(br)==2
    st1=classify_result(br[0]); st2=classify_result(br[1])
    log('after1=',st1,'after2=',st2)
    assert st1=='ok', f'next candidate not ok: {br[0]}'
    assert st2=='sorry', f'after2 should be sorry (proves it was actually checked), got {st2}: {br[1]}'

    log('PASS: strict REPL-kill test')
    return 0

if __name__=='__main__':
    try:
        sys.exit(main())
    except AssertionError as e:
        print('FAIL:', e, file=sys.stderr)
        sys.exit(2)
