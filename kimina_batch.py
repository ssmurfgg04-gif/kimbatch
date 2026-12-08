#!/usr/bin/env python3
"""Thin wrapper over Kimina Lean Server (REPL-pool). NOT a standalone verifier.

Normalizes to a stable per-candidate JSONL contract for the AI-generate->check->feedback loop.
Requires a running Kimina server. Does not replace Kimina.

Status enum (forward-compatible):
  ok | sorry | kernel_reject | elab_error | timeout | oom | infra_error | budget_exceeded | aborted

Notes / limitations (ship with these understood):
- sorry is NON-OK (incomplete proof). Kimina reports it as warning+sorries with no top-level error.
- oom: emitted on explicit OOM signals (e.g. patch emits "likely OOM killed") OR best-effort when
  REPL dies with no output (exit code present). Upstream Kimina without patch may still surface as
  HTTP 500/infra_error in some paths; classification is best-effort, non-ok+recovery is the key guarantee.
- kernel_reject is CONSERVATIVE/FUTURE-FACING (not fully exercised): defaults to elab_error unless
  explicit kernel markers are present and no elab markers are present. For bucket 1, "failed" is the
  key signal; the layer (kernel vs elaborator) is secondary.
- peak_rss_mb is always null (Kimina does not provide it). Do not fake.
- Concurrency safety: relies on Kimina REPL-pool model (no concurrent lake env lean on one workspace).
- Global budget is dispatch-side (coarse); in-flight batch may finish.
"""
from __future__ import annotations
import argparse, json, sys, time, urllib.request
from typing import Any

STATUS_OK = "ok"
STATUS_KERNEL_REJECT = "kernel_reject"   # conservative/future-facing
STATUS_ELAB_ERROR = "elab_error"
STATUS_SORRY = "sorry"                    # incomplete proof
STATUS_TIMEOUT = "timeout"
STATUS_OOM = "oom"                        # reserved; emitted only on explicit OOM signal
STATUS_INFRA_ERROR = "infra_error"
STATUS_BUDGET_EXCEEDED = "budget_exceeded"
STATUS_ABORTED = "aborted"

OOM_SIGNALS = ("bad_alloc", "cannot allocate memory", "out of memory", "oom", "killed process", "signal 9", "likely oom", "rlimit_as")
TIMEOUT_SIGNALS = ("timed out", "timeout")
INFRA_SIGNALS = ("no available repl", "repl", "connection", "server error", "broken pipe", "client disconnected", "http error 500")

def _lower(s: Any) -> str:
    return s.lower() if isinstance(s, str) else ""

def likely_cause(err: Any, resp: dict[str,Any]|None) -> str|None:
    e = _lower(err)
    if not e:
        return None
    if any(s in e for s in OOM_SIGNALS):
        return "repl_crash_after_large_alloc_or_oom_signal"
    if "produced no output" in e and "exit=" in e:
        return "repl_no_output_likely_oom"
    if "json decode" in e or "no output" in e:
        return "json_decode_fail_or_repl_died"
    if "http error 500" in e:
        return "http_500"
    if "timed out" in e or "timeout" in e:
        return "timeout"
    if "no available repl" in e:
        return "no_available_repl"
    if "connection refused" in e or "urlopen error" in e:
        return "server_unreachable"
    return "infra_error_unclassified"

def classify(resp: dict[str, Any]) -> tuple[str, str | None, str | None]:
    """Return (status, detail, likely_cause)."""
    err = resp.get("error")
    err_l = _lower(err)
    payload = resp.get("response") or {}
    messages = payload.get("messages") or []
    sorries = payload.get("sorries") or []

    if err:
        if any(s in err_l for s in TIMEOUT_SIGNALS):
            return STATUS_TIMEOUT, err, "timeout"
        if any(s in err_l for s in OOM_SIGNALS):
            # explicit OOM signal (patch or runtime message)
            return STATUS_OOM, err, "repl_crash_after_large_alloc_or_oom_signal"
        if "produced no output" in err_l and "exit=" in err_l:
            # best-effort: REPL died with no JSON output (common OOM/RLIMIT/SIGKILL path)
            return STATUS_OOM, err, "repl_no_output_likely_oom"
        return STATUS_INFRA_ERROR, err, likely_cause(err, resp)

    has_error = any(m.get("severity") == "error" for m in messages)
    has_sorry = len(sorries) > 0 or any("sorry" in _lower(m.get("data")) and m.get("severity") == "warning" for m in messages)

    if has_error:
        blob = "\n".join(_lower(m.get("data")) for m in messages if m.get("severity") == "error")
        k = any(x in blob for x in ("(kernel)", "declaration has metavariables", "(deterministic) timeout"))
        e = any(x in blob for x in ("unknown identifier","unknown constant","failed to synthesize","unknown tactic","no goals to be solved","unsolved goals","type mismatch","application type mismatch","tactic `","not found","expected"))
        if k and not e:
            # reserved: kernel_reject not emitted (bucket 1 = pass/fail). Map to elab_error.
            return STATUS_ELAB_ERROR, (blob[:300] or None), "kernel_marker_reserved_as_elab_error"
        return STATUS_ELAB_ERROR, (blob[:300] or None), "lean_error_message"

    if has_sorry:
        goal = sorries[0].get("goal") if sorries else None
        return STATUS_SORRY, f"sorry present (goal={goal!r})" if goal else "sorry present", "sorry"

    if isinstance(payload, dict) and ("env" in payload or messages == []):
        return STATUS_OK, None, None
    return STATUS_INFRA_ERROR, "unrecognized response shape", "unrecognized_response_shape"

import os, threading

REPL_EXE_DEFAULT = "repl"

def _repl_pids(repl_exe: str):
    pids=[]
    try:
        for name in os.listdir('/proc'):
            if not name.isdigit(): continue
            try:
                cmd = open(f'/proc/{name}/cmdline','rb').read().replace(b'\x00',b' ').decode(errors='ignore').strip()
            except Exception:
                continue
            if cmd == repl_exe or (os.path.basename(cmd) == 'repl' and repl_exe.endswith('/repl')):
                pids.append(int(name))
    except Exception:
        pass
    return pids

def _read_vmhwm_kb(pid:int):
    try:
        for line in open(f'/proc/{pid}/status'):
            if line.startswith('VmHWM:'):
                return int(line.split()[1])
    except Exception:
        return None
    return None

def _clear_refs(pids):
    ok=False
    for pid in pids:
        try:
            with open(f'/proc/{pid}/clear_refs','w') as f:
                f.write('5\n')
            ok=True
        except Exception:
            pass
    return ok

def _read_vmrss_kb(pid:int):
    try:
        for line in open(f'/proc/{pid}/status'):
            if line.startswith('VmRSS:'):
                return int(line.split()[1])
    except Exception:
        return None
    return None

def _sample_repl_rss_mb(repl_exe: str, stop: threading.Event, out: dict, clear_first: bool=False):
    peak_hwm = 0
    peak_rss = 0
    pids = _repl_pids(repl_exe)
    cleared = False
    if clear_first:
        cleared = _clear_refs(pids)
    while not stop.is_set():
        for pid in _repl_pids(repl_exe):
            kb=_read_vmhwm_kb(pid); rss=_read_vmrss_kb(pid)
            if kb: peak_hwm=max(peak_hwm, kb/1024.0)
            if rss: peak_rss=max(peak_rss, rss/1024.0)
        stop.wait(0.2)
    for pid in _repl_pids(repl_exe):
        kb=_read_vmhwm_kb(pid); rss=_read_vmrss_kb(pid)
        if kb: peak_hwm=max(peak_hwm, kb/1024.0)
        if rss: peak_rss=max(peak_rss, rss/1024.0)
    # VmHWM clear_refs often does not reset on this kernel/config; prefer VmRSS peak sampling (10ms).
    out['peak_vmrss_mb'] = round(peak_rss,2) if peak_rss>0 else None
    out['peak_vmhwm_mb'] = round(peak_hwm,2) if peak_hwm>0 else None
    if peak_rss > 0:
        out['rss_method'] = 'vmrss_peak_sample'
        out['peak_rss_mb'] = round(peak_rss,2)
    elif peak_hwm > 0:
        out['rss_method'] = 'vmhwm_reset' if cleared else 'vmhwm_sample'
        out['peak_rss_mb'] = round(peak_hwm,2)
    else:
        out['rss_method'] = 'unavailable'
        out['peak_rss_mb'] = None

def post_check(base: str, snippets: list[dict[str, Any]], timeout: float, reuse: bool, debug: bool, infotree: str|None, repl_exe: str|None=None, clear_rss: bool=False, rss_method: str='unavailable'):
    payload = {"snippets": snippets, "timeout": timeout, "debug": debug, "reuse": reuse}
    if infotree:
        payload["infotree"] = infotree
    data = json.dumps(payload).encode()
    req = urllib.request.Request(base.rstrip("/") + "/api/check", data=data, headers={"Content-Type":"application/json"})
    rss = {'peak_rss_mb': None, 'rss_method': 'unavailable'}
    stop = threading.Event()
    sampler = None
    if repl_exe and rss_method == 'vmrss':
        sampler = threading.Thread(target=_sample_repl_rss_mb, args=(repl_exe, stop, rss, clear_rss), daemon=True)
        sampler.start()
    try:
        with urllib.request.urlopen(req, timeout=max(timeout*len(snippets), timeout+30)) as r:
            res = json.loads(r.read())
    finally:
        stop.set()
        if sampler: sampler.join(timeout=1)
    res['_peak_rss_mb'] = rss['peak_rss_mb'] if rss_method=='vmrss' else None
    res['_rss_method'] = (rss.get('rss_method','unavailable') if sampler else 'unavailable')
    return res

SUSPECT_CAUSES = {"repl_crash_after_large_alloc_or_oom_signal","repl_no_output_likely_oom","json_decode_fail_or_repl_died","http_500","no_available_repl","server_unreachable"}

def normalize_item(item: dict[str, Any], resp: dict[str, Any] | None, *, status_override: str|None=None, err_override: str|None=None, cause_override: str|None=None, rss_method: str|None=None, oom_available: bool|None=None, recovered: bool=False, attempts: int=1) -> dict[str, Any]:
    if resp is None:
        status = status_override or STATUS_INFRA_ERROR
        detail = err_override
        cause = cause_override or likely_cause(err_override, None)
        wall_ms = None
        raw_error = err_override
        messages_summary = None
        repl_uuid = None
    else:
        status, detail, cause = classify(resp)
        if status_override:
            status, detail, cause = status_override, (err_override or detail), (cause_override or cause)
        wall_s = resp.get("time")
        wall_ms = int(wall_s*1000) if isinstance(wall_s,(int,float)) else None
        raw_error = resp.get("error")
        payload = resp.get("response") or {}
        msgs = payload.get("messages") or []
        messages_summary = [{"severity":m.get("severity"),"data":(m.get("data") or "")[:240]} for m in msgs[:5]] or None
        diag = resp.get("diagnostics") or {}
        repl_uuid = diag.get("repl_uuid")
    rec = {
        "schema_version": "1.0.0",
        "id": item["id"],
        "path": item.get("path"),
        "status": status,
        "likely_cause": cause,
        "wall_ms": wall_ms,
        "peak_rss_mb": None,  # best-effort Linux /proc VmHWM; null if unavailable
        "rss_method": rss_method or "unavailable",
        "cache": {"reuse": bool(item.get("reuse", True))},
        "error": raw_error[:500] if isinstance(raw_error,str) else raw_error,
        "detail": detail[:500] if isinstance(detail,str) else detail,
        "messages": messages_summary,
        "diagnostics": {"repl_uuid": repl_uuid} if repl_uuid else None,
    }
    if oom_available is not None:
        rec["oom_available"] = oom_available
    rec["recovered"] = recovered
    rec["attempts"] = attempts
    return rec

def load_items(path: str) -> list[dict[str, Any]]:
    items = []
    with open(path, 'rb') as f:
        for n, raw in enumerate(f, 1):
            try:
                line = raw.decode('utf-8').strip()
            except UnicodeDecodeError:
                line = raw.decode('utf-8', errors='replace').strip()
                # keep record but mark as bad utf8
                items.append({"id": f"bad_utf8_line_{n}", "code": "", "priority": 0, "reuse": True, "_load_error": "invalid_utf8"})
                continue
            if not line: continue
            try:
                obj = json.loads(line)
            except Exception as e:
                items.append({"id": f"bad_json_line_{n}", "code": "", "priority": 0, "reuse": True, "_load_error": f"invalid_json:{e}"})
                continue
            if "id" not in obj:
                obj["id"] = obj.get("path") or f"item_{len(items)}"
            if "code" not in obj:
                obj["_load_error"] = "missing_code"
                obj["code"] = ""
            obj.setdefault("priority", 0)
            obj.setdefault("reuse", True)
            items.append(obj)
    return items

def order_items(items: list[dict[str,Any]], order: str) -> list[dict[str,Any]]:
    if order == "fifo":
        return list(items)
    if order == "priority":
        return sorted(items, key=lambda x:(-int(x.get("priority",0)), str(x["id"])))
    raise SystemExit(f"unknown order: {order}")

UNSAFE_TOKENS = ("#eval", "#run_cmd", "#run", "native_decide", "unsafe ", "IO.Process", "System.IO")

def unsafe_reason(code:str) -> str|None:
    for tok in UNSAFE_TOKENS:
        if tok in code:
            return f"rejected token: {tok.strip()}"
    return None

OOM_AVAILABLE = None
RSS_METHOD_DEFAULT = 'unavailable'

def main():
    global OOM_AVAILABLE, RSS_METHOD_DEFAULT
    ap = argparse.ArgumentParser(description="Kimina batch wrapper (status/budget/priority/early-abort/JSONL)")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--input", required=True, help="JSONL with {id,code,path?,priority?,reuse?}")
    ap.add_argument("--out", default="-")
    ap.add_argument("--timeout", type=float, default=30.0, help="per-snippet timeout (s)")
    ap.add_argument("--global-wall-secs", type=float, default=None)
    ap.add_argument("--order", choices=["fifo","priority"], default="fifo")
    ap.add_argument("--early-abort", action="store_true")
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--workers", type=int, default=None, help='alias for --batch-size (dispatch concurrency per request; Kimina MAX_REPLS is the real parallelism)')
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--infotree", default=None)
    ap.add_argument("--repl-exe", default=os.environ.get("KIMINA_REPL_EXE", REPL_EXE_DEFAULT), help="REPL binary path for best-effort peak RSS sampling (Linux /proc)")
    ap.add_argument("--no-rss", action="store_true", help="disable peak RSS sampling")
    ap.add_argument("--rss-method", choices=["unavailable","vmrss"], default="unavailable", help="Default unavailable (no misleading constant). vmrss = best-effort Linux /proc VmRSS peak sampling.")
    ap.add_argument("--reject-eval", action="store_true", help="best-effort heuristic; reject candidates containing #eval/#run/native_decide/unsafe/IO.Process (off by default)")
    ap.add_argument("--max-retries", type=int, default=1)
    ap.add_argument("--restart-on-crash", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--server-restart-cmd", default=None)
    args = ap.parse_args()

    if args.workers is not None: args.batch_size = args.workers
    OOM_AVAILABLE = os.environ.get('KIMINA_OOM_PATCH') == '1'
    if os.environ.get('KIMINA_OOM_PATCH') == '0':
        OOM_AVAILABLE = False
    if OOM_AVAILABLE is False:
        print('WARNING: KIMINA_OOM_PATCH=0 (unpatched). OOM may surface as infra_error/http_500.', file=sys.stderr)
    items = order_items(load_items(args.input), args.order)
    out = sys.stdout if args.out == "-" else open(args.out, "w")
    spent = 0.0
    aborted = False
    abort_reason = None
    counts: dict[str,int] = {}

    def emit(rec):
        counts[rec["status"]] = counts.get(rec["status"],0)+1
        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out.flush()

    def do_restart(reason):
        if args.restart_on_crash and args.server_restart_cmd:
            print(f'INFO: pool suspect ({reason}); running restart cmd', file=sys.stderr)
            rc = os.system(args.server_restart_cmd)
            time.sleep(2.0)
            return rc == 0
        return False

    def run_batch(batch_items):
        snippets = [{"id":it["id"], "code":it["code"]} for it in batch_items]
        t0 = time.time()
        last_err = None
        res = None
        for http_try in range(2):
            try:
                res = post_check(args.base, snippets, timeout=args.timeout, reuse=all(it.get("reuse",True) for it in batch_items), debug=args.debug, infotree=args.infotree, repl_exe=(None if args.no_rss else args.repl_exe), clear_rss=True, rss_method=args.rss_method)
                last_err = None
                break
            except Exception as e:
                last_err = e
                if http_try == 0:
                    time.sleep(0.5)
                    continue
        return res, last_err, time.time()-t0

    i = 0
    while i < len(items):
        batch = items[i:i+args.batch_size]
        i += len(batch)
        if args.global_wall_secs is not None and spent >= args.global_wall_secs:
            for it in batch:
                emit(normalize_item(it, None, status_override=STATUS_BUDGET_EXCEEDED, err_override="global wall budget exceeded", cause_override="budget_exceeded", rss_method='unavailable', oom_available=OOM_AVAILABLE, attempts=0))
            continue
        if aborted:
            for it in batch:
                emit(normalize_item(it, None, status_override=STATUS_ABORTED, err_override=abort_reason, cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, attempts=0))
            continue

        safe_batch = []
        for it in batch:
            if it.get('_load_error'):
                rec = normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override=it['_load_error'], cause_override='input_load_error', rss_method='unavailable', oom_available=OOM_AVAILABLE, attempts=0)
                emit(rec)
                if args.early_abort:
                    aborted, abort_reason = True, f"early abort after infra_error:{it['id']}"
                continue
            if args.reject_eval:
                reason = unsafe_reason(it.get("code",""))
                if reason:
                    rec = normalize_item(it, None, status_override="unsafe_rejected", err_override=reason, cause_override="unsafe_rejected", rss_method='unavailable', oom_available=OOM_AVAILABLE, attempts=0)
                    emit(rec)
                    if args.early_abort:
                        aborted, abort_reason = True, f"early abort after unsafe_rejected:{it['id']}"
                    continue
            if aborted:
                emit(normalize_item(it, None, status_override=STATUS_ABORTED, err_override=abort_reason, cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, attempts=0))
                continue
            safe_batch.append(it)
        if not safe_batch:
            continue

        res, last_err, dt = run_batch(safe_batch)
        spent += dt
        attempts_used = 1
        recovered_flag = False
        if last_err is not None:
            cause = likely_cause(str(last_err), None) or 'http_500'
            if cause in SUSPECT_CAUSES and attempts_used <= args.max_retries:
                do_restart(cause)
                res2, err2, dt2 = run_batch(safe_batch)
                spent += dt2
                attempts_used = 2
                if err2 is None:
                    res, last_err, recovered_flag = res2, None, True
                else:
                    last_err = err2
            if last_err is not None:
                for it in safe_batch:
                    emit(normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override=f"batch request failed: {last_err}", cause_override=likely_cause(str(last_err),None), rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=recovered_flag, attempts=attempts_used))
                if args.early_abort:
                    aborted, abort_reason = True, "early abort after infra_error"
                continue

        results = res.get("results", [])
        peak_rss_mb = res.get('_peak_rss_mb')
        by_id = {r.get("id"): r for r in results}

        for it in safe_batch:
            if aborted:
                emit(normalize_item(it, None, status_override=STATUS_ABORTED, err_override=abort_reason, cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, attempts=attempts_used))
                continue
            resp = by_id.get(it["id"])
            if resp is None:
                rec = normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override="missing result from server", cause_override="missing_result", rss_method=res.get('_rss_method'), oom_available=OOM_AVAILABLE, recovered=recovered_flag, attempts=attempts_used)
            else:
                rec = normalize_item(it, resp, rss_method=res.get('_rss_method'), oom_available=OOM_AVAILABLE, recovered=recovered_flag, attempts=attempts_used)
                if peak_rss_mb is not None: rec['peak_rss_mb']=peak_rss_mb
                # per-candidate suspect recovery
                if rec['status'] in (STATUS_INFRA_ERROR, STATUS_OOM) and rec.get('likely_cause') in SUSPECT_CAUSES and attempts_used <= args.max_retries:
                    do_restart(rec.get('likely_cause'))
                    res2, err2, dt2 = run_batch([it])
                    spent += dt2
                    if err2 is None:
                        by2 = {r.get('id'):r for r in (res2.get('results') or [])}
                        resp2 = by2.get(it['id'])
                        if resp2 is not None:
                            rec2 = normalize_item(it, resp2, rss_method=res2.get('_rss_method'), oom_available=OOM_AVAILABLE, recovered=True, attempts=2)
                            if res2.get('_peak_rss_mb') is not None: rec2['peak_rss_mb']=res2.get('_peak_rss_mb')
                            rec = rec2
                        else:
                            rec['attempts']=2; rec['recovered']=False
                    else:
                        rec['attempts']=2; rec['recovered']=False; rec['error']=f"batch request failed: {err2}"; rec['detail']=rec['error']; rec['likely_cause']=likely_cause(str(err2),None)
            emit(rec)
            if args.early_abort and rec["status"] != STATUS_OK:
                aborted, abort_reason = True, f"early abort after {rec['status']}:{rec['id']}"

    summary = {"total": len(items), "spent_wall_s": round(spent,3), "counts": counts,
               "order": args.order, "early_abort": args.early_abort, "global_wall_secs": args.global_wall_secs,
               "status_enum_emitted": [STATUS_OK,STATUS_SORRY,STATUS_ELAB_ERROR,STATUS_TIMEOUT,STATUS_OOM,STATUS_INFRA_ERROR,STATUS_BUDGET_EXCEEDED,STATUS_ABORTED],
               "status_enum_reserved": [STATUS_KERNEL_REJECT],
               "notes": {"oom":"emitted only on explicit OOM signal; upstream Kimina may surface as infra_error without patch","kernel_reject":"reserved/not emitted; mapped to elab_error","sorry":"non-ok (includes admit)","peak_rss_mb":"best-effort Linux /proc VmRSS sampling; null when unavailable","recovered":"true when a suspect-crash candidate succeeded after retry"}}
    print(json.dumps(summary, sort_keys=True), file=sys.stderr)
    if out is not sys.stdout:
        out.close()

if __name__ == "__main__":
    main()
