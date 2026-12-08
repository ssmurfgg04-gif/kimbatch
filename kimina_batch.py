#!/usr/bin/env python3
"""Thin wrapper over Kimina Lean Server (REPL-pool). NOT a standalone verifier.

Normalizes to a stable per-candidate JSONL contract for the AI-generate->check->feedback loop.
Requires a running Kimina server. Does not replace Kimina.

Status enum (forward-compatible):
  ok | sorry | kernel_reject | elab_error | timeout | oom | infra_error | budget_exceeded | aborted

Notes / limitations (ship with these understood):
- sorry is NON-OK (incomplete proof). Kimina reports it as warning+sorries with no top-level error.
- oom: emitted on explicit OOM signals (e.g. patch emits "likely OOM killed") OR on positive-evidence
  no-output REPL death (exit -9/-6/137/rlimit_as). Ambiguous no-output (exit=None/unknown) is classified
  as infra_error/repl_no_output_exit (honest). Upstream without patch may surface as HTTP 500/infra_error.
- kernel_reject is CONSERVATIVE/FUTURE-FACING (not fully exercised): defaults to elab_error unless
  explicit kernel markers are present and no elab markers are present. For bucket 1, "failed" is the
  key signal; the layer (kernel vs elaborator) is secondary.
- peak_rss_mb is null by default (rss_method=unavailable). With --rss-method vmrss it is a best-effort
  batch-level Linux /proc VmRSS sample (not per-snippet, not precise).
- Concurrency safety: relies on Kimina REPL-pool model (no concurrent lake env lean on one workspace).
- Global budget is dispatch-side (coarse); in-flight batch may finish.
"""
from __future__ import annotations
import argparse, hashlib, json, os, pathlib, re, subprocess, sys, tempfile, time, urllib.request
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
STATUS_UNSAFE_REJECTED = "unsafe_rejected"
STATUS_MODULE_NOT_FOUND = "module_not_found"
SCHEMA_VERSION = "1.1.0"

OOM_SIGNALS = ("bad_alloc", "cannot allocate memory", "out of memory", "oom-kill", "oom_kill", "out_of_memory", "signal 9", "sigkill", "likely oom", "rlimit_as")
TIMEOUT_SIGNALS = ("timed out", "timeout")

def _lower(s: Any) -> str:
    return s.lower() if isinstance(s, str) else ""

def likely_cause(err: Any, resp: dict[str,Any]|None) -> str|None:
    e = _lower(err)
    if not e:
        return None
    if any(s in e for s in OOM_SIGNALS):
        return "repl_crash_after_large_alloc_or_oom_signal"
    if "produced no output" in e and "exit=" in e:
        return "repl_no_output_exit"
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

    if err:
        if any(s in err_l for s in TIMEOUT_SIGNALS):
            return STATUS_TIMEOUT, err, "timeout"
        if any(s in err_l for s in OOM_SIGNALS):
            # explicit OOM signal (patch or runtime message)
            cause = "repl_killed_by_rlimit" if ("rlimit" in err_l or "killed by rlimit_as/oom" in err_l or any(x in err_l for x in ("exit=134","exit=-6","sigabrt"))) else "repl_crash_after_large_alloc_or_oom_signal"
            return STATUS_OOM, err, cause
        if "produced no output" in err_l and "exit=" in err_l:
            # No-output REPL death. Only call it OOM when there is positive evidence.
            # exit=None is ambiguous (killed before reaped / timeout path) -> infra_error.
            exit_oom = any(x in err_l for x in ("exit=-9", "exit=-6", "exit=137", "exit=9", "exit=134", "rlimit_as"))
            if exit_oom:
                return STATUS_OOM, err, "repl_no_output_likely_oom"
            return STATUS_INFRA_ERROR, err, "repl_no_output_exit"
        return STATUS_INFRA_ERROR, err, likely_cause(err, resp)

    payload = resp.get("response")
    # Strict: only a successful CommandResponse-shaped payload can be "ok".
    # REPL Error shape is {"message": "..."} and must NOT be classified as ok.
    if not isinstance(payload, dict):
        return STATUS_INFRA_ERROR, "missing/invalid response payload", "missing_response"
    if "message" in payload and "env" not in payload:
        msg = payload.get("message")
        return STATUS_INFRA_ERROR, (msg[:300] if isinstance(msg, str) else "repl error message"), "repl_error_message"

    messages = payload.get("messages")
    if messages is None:
        messages = []
    if not isinstance(messages, list):
        return STATUS_INFRA_ERROR, "invalid messages shape", "unrecognized_response_shape"
    # Strict shape: every message must carry a known severity and string data.
    # A bare {} (or missing/invalid severity/data) is malformed, never "ok".
    for m in messages:
        if not isinstance(m, dict) or m.get("severity") not in ("error", "warning", "info") or not isinstance(m.get("data"), str):
            return STATUS_INFRA_ERROR, "invalid message entry shape", "unrecognized_response_shape"
    sorries = payload.get("sorries")
    if sorries is None:
        sorries = []
    if not isinstance(sorries, list):
        return STATUS_INFRA_ERROR, "invalid sorries shape", "unrecognized_response_shape"
    if any(not isinstance(s, dict) for s in sorries):
        return STATUS_INFRA_ERROR, "invalid sorry entry shape", "unrecognized_response_shape"

    has_error = any(isinstance(m, dict) and m.get("severity") == "error" for m in messages)
    has_sorry = len(sorries) > 0 or any(isinstance(m, dict) and "sorry" in _lower(m.get("data")) for m in messages)

    if has_error:
        blob = "\n".join(_lower(m.get("data")) for m in messages if isinstance(m, dict) and m.get("severity") == "error")
        k = any(x in blob for x in ("(kernel)", "declaration has metavariables", "(deterministic) timeout"))
        e = any(x in blob for x in ("unknown identifier","unknown constant","failed to synthesize","unknown tactic","no goals to be solved","unsolved goals","type mismatch","application type mismatch","tactic `","not found","expected"))
        if k and not e:
            # reserved: kernel_reject not emitted (bucket 1 = pass/fail). Map to elab_error.
            return STATUS_ELAB_ERROR, (blob[:300] or None), "kernel_marker_reserved_as_elab_error"
        return STATUS_ELAB_ERROR, (blob[:300] or None), "lean_error_message"

    if has_sorry:
        goal = sorries[0].get("goal") if sorries and isinstance(sorries[0], dict) else None
        return STATUS_SORRY, f"sorry present (goal={goal!r})" if goal else "sorry present", "sorry"

    if "env" in payload:
        return STATUS_OK, None, None
    return STATUS_INFRA_ERROR, "unrecognized response shape", "unrecognized_response_shape"

import os, threading

REPL_EXE_DEFAULT = "repl"

def _repl_pids(repl_exe: str):
    pids=[]
    target = os.path.basename(str(repl_exe).rstrip('/')) if repl_exe else ''
    if not target:
        return pids
    try:
        for name in os.listdir('/proc'):
            if not name.isdigit(): continue
            pid = int(name)
            if pid == os.getpid():
                continue
            try:
                raw = open(f'/proc/{name}/cmdline','rb').read()
            except Exception:
                continue
            tokens = [t.decode(errors='ignore') for t in raw.split(b'\x00') if t]
            if any(os.path.basename(t) == target for t in tokens):
                pids.append(pid)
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
        t_send = time.monotonic()
        with urllib.request.urlopen(req, timeout=max(timeout*len(snippets), timeout+30)) as r:
            first = r.read(1)
            t_first = time.monotonic()
            rest = r.read()
            res = json.loads((first or b'') + (rest or b''))
            header_ms = int((t_first - t_send) * 1000)
    except Exception:
        raise
    finally:
        stop.set()
        if sampler: sampler.join(timeout=1)
    # normalize to contract enum: unavailable|vmrss
    raw = rss.get('rss_method','unavailable') if sampler else 'unavailable'
    res['_rss_method'] = 'vmrss' if str(raw).startswith('vmrss') or str(raw).startswith('vmhwm') else 'unavailable'
    res['_peak_rss_mb'] = rss.get('peak_rss_mb') if rss_method == 'vmrss' else None
    res['_header_ms'] = max(0, header_ms)
    return res


def call_server(base: str, body: dict[str, Any], timeout_s: float = 60.0):
    """Call Kimina /api/check. Returns (result_dict_or_None, err_str_or_None)."""
    try:
        snippets = body.get('snippets') or []
        timeout = float(body.get('timeout', 30))
        reuse = bool(body.get('reuse', False))
        debug = bool(body.get('debug', False))
        infotree = body.get('infotree_type')
        repl_exe = body.get('repl_exe')
        rss_method = body.get('rss_method', 'unavailable')
        res = post_check(base, snippets, timeout=timeout, reuse=reuse, debug=debug, infotree=infotree, repl_exe=repl_exe, clear_rss=True, rss_method=rss_method)
        return res, None
    except Exception as e:
        return None, str(e)

# Retry classification (Fix 1): deterministic results are never retried;
# transient results get exactly one retry (when --max-retries >= 1).
DETERMINISTIC_STATUSES = {STATUS_OK, STATUS_ELAB_ERROR, STATUS_MODULE_NOT_FOUND, STATUS_SORRY, STATUS_UNSAFE_REJECTED, STATUS_ABORTED, STATUS_BUDGET_EXCEEDED}
DETERMINISTIC_CAUSES = {"missing_in_repo", "missing_external", "lean_error_message", "kernel_marker_reserved_as_elab_error", "sorry", "rejected_unsafe_token", "unknown_constant"}
TRANSIENT_STATUSES = {STATUS_TIMEOUT, STATUS_OOM}
TRANSIENT_INFRA_CAUSE_PREFIXES = ("repl_crash", "repl_killed_by_rlimit", "repl_no_output", "json_decode_fail", "http_500", "server_unreachable", "missing_result", "missing_response", "repl_error_message", "unrecognized_response_shape")
TRANSIENT_INFRA_CAUSES = {"no_available_repl", "batch_request_failed", "request_failed", "timeout"}
# Back-compat aliases
SUSPECT_STATUSES = TRANSIENT_STATUSES | {STATUS_INFRA_ERROR}
SUSPECT_CAUSES = set(TRANSIENT_INFRA_CAUSES) | {"repl_crash_after_large_alloc_or_oom_signal", "repl_killed_by_rlimit", "repl_no_output_likely_oom", "repl_no_output_exit", "json_decode_fail_or_repl_died", "http_500", "server_unreachable"}

def _cause_str(rec) -> str:
    c = rec.get("likely_cause") if isinstance(rec, dict) else None
    return c if isinstance(c, str) else ""

def is_deterministic_record(rec) -> bool:
    if not isinstance(rec, dict):
        return False
    if rec.get("status") in DETERMINISTIC_STATUSES:
        return True
    if _cause_str(rec) in DETERMINISTIC_CAUSES:
        return True
    err = _lower(rec.get("error") or rec.get("detail"))
    return ("unknown constant" in err or "unknown identifier" in err) and rec.get("status") == STATUS_ELAB_ERROR

def is_transient_record(rec) -> bool:
    if not isinstance(rec, dict) or is_deterministic_record(rec):
        return False
    st = rec.get("status")
    if st in TRANSIENT_STATUSES:
        return True
    if st != STATUS_INFRA_ERROR:
        return False
    cause = _cause_str(rec)
    if cause in TRANSIENT_INFRA_CAUSES:
        return True
    return any(cause.startswith(pref) for pref in TRANSIENT_INFRA_CAUSE_PREFIXES)

def effective_max_retries(max_retries) -> int:
    """Exactly one retry for transient failures; zero if disabled. Never more."""
    try:
        return 1 if int(max_retries) >= 1 else 0
    except Exception:
        return 0

def normalize_code_for_hash(code: str) -> str:
    # CRLF->LF and trailing whitespace at EOF only. Per-line trailing spaces
    # are significant (e.g. inside Lean string literals) and must differ.
    text = code.replace("\r\n", "\n").replace("\r", "\n")
    return text.rstrip()

def content_hash_normalized(code: str) -> str:
    return hashlib.sha256(normalize_code_for_hash(code).encode("utf-8", errors="replace")).hexdigest()

def parse_mem_mb(v) -> int:
    """Parse Kimina-style memory: int = GiB*1024 (matches settings validator), '512M', '8G'. Bare numeric strings raise (suffix required)."""
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return int(v) * 1024
    s = str(v).strip()
    m = re.fullmatch(r"(\d+)([MmGg])", s)
    if not m:
        raise ValueError(f"memory string requires M/G suffix (e.g. 8G, 512M): {v!r}")
    n = int(m.group(1)); unit = m.group(2).lower()
    return n if unit == "m" else n * 1024

def rss_exceeds(rss_mb, budget_mb, fraction: float = 0.8) -> bool:
    return isinstance(rss_mb, (int, float)) and isinstance(budget_mb, (int, float)) and budget_mb > 0 and rss_mb > fraction * budget_mb

def _append_recycle_log(path: str, record: dict) -> None:
    try:
        fp = pathlib.Path(path)
        if str(fp.parent) not in ("", "."):
            fp.parent.mkdir(parents=True, exist_ok=True)
        rec = dict(record); rec.setdefault("ts", round(time.time(), 3))
        with open(fp, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except Exception:
        pass

def normalize_item(item: dict[str, Any], resp: dict[str, Any] | None, *, status_override: str|None=None, err_override: str|None=None, cause_override: str|None=None, rss_method: str|None=None, oom_available: bool|None=None, recovered: bool=False, attempts: int=1, peak_rss_mb: Any=None, queue_ms: int|None=None, header_ms_batch: int|None=None) -> dict[str, Any]:
    if resp is None:
        status = status_override or STATUS_INFRA_ERROR
        detail = err_override
        cause = cause_override or likely_cause(err_override, None)
        body_ms = None
        raw_error = err_override
        messages_summary = None
        repl_uuid = None
    else:
        status, detail, cause = classify(resp)
        if status_override:
            status, detail, cause = status_override, (err_override or detail), (cause_override or cause)
        wall_s = resp.get("time") if isinstance(resp, dict) else None
        body_ms = int(wall_s*1000) if isinstance(wall_s,(int,float)) else None
        raw_error = resp.get("error") if isinstance(resp, dict) else None
        payload = resp.get("response") if isinstance(resp, dict) else None
        if not isinstance(payload, dict):
            payload = {}
        msgs = payload.get("messages")
        if not isinstance(msgs, list):
            msgs = []
        safe_msgs = []
        for m in msgs[:5]:
            if isinstance(m, dict):
                safe_msgs.append({"severity":m.get("severity"),"data":(str(m.get("data") or ""))[:240]})
        messages_summary = safe_msgs or None
        diag = resp.get("diagnostics") if isinstance(resp, dict) else None
        if not isinstance(diag, dict):
            diag = {}
        repl_uuid = diag.get("repl_uuid")
    header_ms = (max(0, int(header_ms_batch) - int(body_ms)) if (isinstance(header_ms_batch,(int,float)) and isinstance(body_ms,(int,float))) else (int(header_ms_batch) if isinstance(header_ms_batch,(int,float)) else None))
    q_ms = int(queue_ms) if isinstance(queue_ms,(int,float)) else None
    if isinstance(body_ms,(int,float)) and isinstance(header_ms_batch,(int,float)):
        total_ms = int(q_ms or 0) + max(0, int(header_ms_batch) - int(body_ms)) + int(body_ms)
    elif isinstance(body_ms,(int,float)):
        total_ms = int(q_ms or 0) + int(body_ms)
    else:
        total_ms = None
    rec = {
        "schema_version": SCHEMA_VERSION,
        "id": item["id"],
        "path": item.get("path"),
        "status": status,
        "likely_cause": cause,
        "body_ms": body_ms,
        "header_ms": header_ms,
        "queue_ms": q_ms,
        "total_ms": total_ms,
        "wall_ms": total_ms,  # deprecated alias for total_ms
        "peak_rss_mb": (peak_rss_mb if (rss_method=='vmrss' and isinstance(peak_rss_mb, (int,float))) else None),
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
    if item.get("_content_hash"):
        rec["content_hash"] = item.get("_content_hash")
        rec["duplicates"] = list(item.get("_duplicates") or [])
    return rec

def _coerce_item(obj: Any, n: int) -> dict[str, Any]:
    if not isinstance(obj, dict):
        return {"id": f"bad_item_{n}", "code": "", "priority": 0, "reuse": True, "_load_error": "invalid_item_not_object", "_idx": n}
    out = dict(obj)
    out["_idx"] = n
    raw_id = out.get("id", out.get("path"))
    if raw_id is None or not isinstance(raw_id, (str, int)):
        out["id"] = f"item_{n}"
        if raw_id is not None:
            out["_load_error"] = "invalid_id_type"
    else:
        out["id"] = str(raw_id)
    if "code" not in out:
        out["_load_error"] = out.get("_load_error") or "missing_code"
        out["code"] = ""
    if not isinstance(out.get("code"), str):
        out["_load_error"] = out.get("_load_error") or "invalid_code_type"
        out["code"] = ""
    pr = out.get("priority", 0)
    if not isinstance(pr, int) or isinstance(pr, bool):
        out["_load_error"] = out.get("_load_error") or "invalid_priority_type"
        out["priority"] = 0
    else:
        out["priority"] = pr
    out.setdefault("reuse", True)
    if isinstance(out.get("code"), str) and out["code"].strip() == "" and "_load_error" not in out:
        out["_load_error"] = "empty_code"
    return out


def load_items(path: str) -> list[dict[str, Any]]:
    p = pathlib.Path(path)
    items: list[dict[str, Any]] = []
    if p.suffix == ".jsonl":
        for n, line in enumerate(p.read_text(errors="replace").splitlines(), 1):
            if not line.strip():
                continue
            try:
                obj = json.loads(line)
            except Exception as e:
                items.append({"id": f"bad_json_line_{n}", "code": "", "priority": 0, "reuse": True, "_load_error": f"invalid_json:{e}", "_idx": n})
                continue
            items.append(_coerce_item(obj, n))
    else:
        obj = json.loads(p.read_text())
        raw = obj if isinstance(obj, list) else (obj.get("snippets") or obj.get("items") or [])
        for n, it in enumerate(raw, 1):
            items.append(_coerce_item(it, n))
    # detect duplicate ids (never silently merge/check wrong one)
    seen: dict[str, int] = {}
    for it in items:
        k = str(it.get("id"))
        if k in seen:
            it["_load_error"] = it.get("_load_error") or "duplicate_id"
        else:
            seen[k] = 1
    return items


def order_items(items: list[dict[str,Any]], order: str) -> list[dict[str,Any]]:
    if order == "fifo":
        return list(items)
    if order == "priority":
        return sorted(items, key=lambda x:(-int(x.get("priority",0)), str(x["id"])))
    if order == "longest-first":
        return sorted(items, key=lambda x:(-len(x.get("code") or ""), -len(parse_imports(x.get("code") or "")), str(x.get("id",""))))
    if order == "shortest-first":
        return sorted(items, key=lambda x:(len(x.get("code") or ""), str(x.get("id",""))))
    raise SystemExit(f"unknown order: {order}")

UNSAFE_TOKENS = ("#eval", "#run_cmd", "#run", "native_decide", "unsafe ", "IO.Process", "IO.FS", "System.IO")

def unsafe_reason(code:str) -> str|None:
    for tok in UNSAFE_TOKENS:
        if tok in code:
            return f"rejected token: {tok.strip()}"
    return None

OOM_AVAILABLE = None
RSS_METHOD_DEFAULT = 'unavailable'


IMPORT_RE = re.compile(r'^\s*import\s+([A-Za-z0-9_\.]+)')

def parse_imports(code: str) -> list[str]:
    mods = []
    for line in (code or '').splitlines():
        m = IMPORT_RE.match(line)
        if m:
            mods.append(m.group(1))
        # stop scanning after first non-import non-empty non-comment once imports started? keep simple
    # de-dup preserve order
    seen=set(); out=[]
    for m in mods:
        if m not in seen:
            seen.add(m); out.append(m)
    return out

def _module_to_rel(module: str) -> str:
    return module.replace('.', os.sep)

def _collect_olean_dirs(project_dir: str) -> list[str]:
    dirs = []
    root = pathlib.Path(project_dir)
    # project lib
    p = root / '.lake' / 'build' / 'lib' / 'lean'
    if p.is_dir(): dirs.append(str(p))
    # package libs
    pkg = root / '.lake' / 'packages'
    if pkg.is_dir():
        for d in pkg.glob('*/.lake/build/lib/lean'):
            if d.is_dir(): dirs.append(str(d))
    # toolchain/lib/lean (best-effort)
    try:
        r = subprocess.run(['lean', '--print-libdir'], capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            lib = r.stdout.strip()
            if lib and os.path.isdir(lib): dirs.append(lib)
    except Exception:
        pass
    # de-dup
    seen=set(); out=[]
    for d in dirs:
        if d not in seen:
            seen.add(d); out.append(d)
    return out

def _has_olean(module: str, olean_dirs: list[str]) -> bool:
    rel = _module_to_rel(module) + '.olean'
    for d in olean_dirs:
        if os.path.exists(os.path.join(d, rel)):
            return True
    return False

def _exists_lean_source(module: str, project_dir: str) -> bool:
    rel = _module_to_rel(module) + '.lean'
    root = pathlib.Path(project_dir)
    # common source locations
    candidates = [root / rel, root / 'lean' / rel, root / 'src' / rel]
    for c in candidates:
        if c.exists():
            return True
    # package sources (best-effort)
    pkg = root / '.lake' / 'packages'
    if pkg.is_dir():
        for c in pkg.glob('*/' + rel):
            if c.exists(): return True
        for c in pkg.glob('*/lean/' + rel):
            if c.exists(): return True
    # fallback: shallow walk limited
    # avoid full expensive walk; check top-level lean dirs
    for base in [root, root/'lean', root/'src']:
        if base.is_dir():
            cand = base / rel
            if cand.exists(): return True
    return False

def preflight_items(items: list[dict[str,Any]], project_dir: str|None, on_missing: str) -> tuple[list[dict[str,Any]], dict[str,Any]]:
    report = {'schema_version':'1.1.0','project_dir':project_dir,'on_missing':on_missing,'total':len(items),'resolvable':0,'missing_in_repo':0,'missing_external':0,'items':[]}
    if not project_dir:
        for it in items:
            report['items'].append({'id':it.get('id'),'class':'unchecked'})
        return items, report
    olean_dirs = _collect_olean_dirs(project_dir)
    out = []
    for it in items:
        code = it.get('code') if isinstance(it.get('code'), str) else ''
        mods = parse_imports(code)
        missing = []
        missing_classes = []
        for m in mods:
            if _has_olean(m, olean_dirs):
                continue
            if _exists_lean_source(m, project_dir):
                missing.append(m); missing_classes.append('missing_in_repo')
            else:
                missing.append(m); missing_classes.append('missing_external')
        if not missing:
            cls = 'resolvable'
            report['resolvable'] += 1
            rec = dict(it)
        else:
            # classify by worst: external > in_repo (either is missing)
            cls = 'missing_external' if 'missing_external' in missing_classes else 'missing_in_repo'
            report[cls] += 1
            rec = dict(it)
            rec['_preflight_class'] = cls
            rec['_missing_modules'] = missing
            if on_missing in ('skip','fail'):
                rec['_preflight_skip'] = True
        report['items'].append({'id':it.get('id'),'path':it.get('path'),'class':cls,'missing':missing})
        out.append(rec)
    return out, report

def _http_json(method: str, url: str, payload: dict|None=None, timeout: float=10.0):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        req.add_header('Content-Type','application/json')
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode('utf-8', errors='replace'))

def _health(base: str, timeout: float=5.0) -> dict:
    return _http_json('GET', base.rstrip('/') + '/health', None, timeout=timeout)

def _wait_health(base: str, timeout_s: float=120.0) -> dict:
    deadline = time.time() + timeout_s
    last = None
    while time.time() < deadline:
        try:
            h = _health(base, timeout=3.0)
            if isinstance(h, dict) and h.get('status') == 'ok':
                return h
            last = h
        except Exception as e:
            last = str(e)
        time.sleep(1)
    raise RuntimeError(f"server not healthy at {base}: {last}")

def _port_in_use(port: int) -> bool:
    import socket
    s = socket.socket()
    try:
        s.settimeout(0.5)
        s.connect(('127.0.0.1', port))
        return True
    except Exception:
        return False
    finally:
        s.close()

def cmd_serve(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog='kimina_batch.py serve')
    ap.add_argument('--project', required=True, help='Lean project dir (LEAN_SERVER_PROJECT_DIR)')
    ap.add_argument('--workers', type=int, default=None, help='MAX_REPLS / LEAN_SERVER_MAX_REPLS')
    ap.add_argument('--port', type=int, default=8000)
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--repl-path', default=os.environ.get('LEAN_SERVER_REPL_PATH') or REPL_EXE_DEFAULT)
    ap.add_argument('--max-repl-mem', default=os.environ.get('LEAN_SERVER_MAX_REPL_MEM') or os.environ.get('MAX_REPL_MEM') or '12G')
    ap.add_argument('--log-level', default=os.environ.get('LEAN_SERVER_LOG_LEVEL','ERROR'))
    ap.add_argument('--kimina-dir', default=os.environ.get('KIMINA_DIR'))
    ap.add_argument('--python', default=sys.executable)
    ap.add_argument('--recycle-log', default=os.environ.get('KIMINA_RECYCLE_LOG') or 'test/recycle.log', help='RSS-watchdog recycle log path (passed to patched Kimina as KIMINA_RECYCLE_LOG)')
    args = ap.parse_args(argv)

    base = f'http://{args.host}:{args.port}'
    if _port_in_use(args.port):
        # try health identity check
        try:
            h = _health(base, timeout=2.0)
            print(json.dumps({'error':'port_in_use','port':args.port,'health':h}, ensure_ascii=False), file=sys.stderr)
        except Exception:
            print(json.dumps({'error':'port_in_use','port':args.port,'detail':'not a healthy managed server'}, ensure_ascii=False), file=sys.stderr)
        return 2

    env = os.environ.copy()
    env['LEAN_SERVER_PROJECT_DIR'] = os.path.abspath(args.project)
    env['LEAN_SERVER_REPL_PATH'] = os.path.abspath(args.repl_path)
    env['LEAN_SERVER_MAX_REPL_MEM'] = str(args.max_repl_mem)
    env['LEAN_SERVER_LOG_LEVEL'] = args.log_level
    env['KIMINA_RECYCLE_LOG'] = os.path.abspath(args.recycle_log)
    env['KIMINA_RSS_WATCHDOG'] = '1'
    env['KIMINA_RSS_WATCHDOG_FRACTION'] = '0.8'
    env.setdefault('LEAN_SERVER_ENVIRONMENT','dev')
    env.setdefault('LEAN_SERVER_DATABASE_URL','')
    if args.workers is not None:
        env['LEAN_SERVER_MAX_REPLS'] = str(args.workers)
        env['MAX_REPLS'] = str(args.workers)
    cwd = args.kimina_dir or os.getcwd()
    cmd = [args.python, '-m', 'server']
    proc = subprocess.Popen(cmd, cwd=cwd, env=env)
    try:
        h = _wait_health(base, timeout_s=180.0)
        # identity check
        hp = os.path.abspath(str(h.get('project_dir') or ''))
        want = os.path.abspath(args.project)
        if hp and hp != want:
            print(json.dumps({'error':'project_mismatch','wanted':want,'got':hp,'health':h}, ensure_ascii=False), file=sys.stderr)
            proc.terminate(); proc.wait(timeout=10)
            return 3
        print(json.dumps({'event':'serve_ready','pid':proc.pid,'base':base,'health':h}, ensure_ascii=False), flush=True)
        return proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        try: proc.wait(timeout=10)
        except Exception: proc.kill()
        return 130
    except Exception as e:
        print(json.dumps({'error':'serve_failed','detail':str(e)}, ensure_ascii=False), file=sys.stderr)
        proc.terminate()
        try: proc.wait(timeout=10)
        except Exception: proc.kill()
        return 1

def cmd_serial(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog='kimina_batch.py serial')
    ap.add_argument('--input', required=True)
    ap.add_argument('--out', default='-')
    ap.add_argument('--project-dir', required=True, help='Lean project dir to run `lake env lean` in')
    ap.add_argument('--timeout', type=float, default=120.0)
    args = ap.parse_args(argv)
    items = load_items(args.input)
    out = sys.stdout if args.out == '-' else open(args.out, 'w')
    t0 = time.monotonic()
    counts = {}
    for it in items:
        code = it.get('code') or ''
        t1 = time.monotonic()
        status = STATUS_INFRA_ERROR; cause='serial_runner_error'; err=None
        body_ms = None
        try:
            with tempfile.NamedTemporaryFile('w', suffix='.lean', delete=False, dir=args.project_dir) as tf:
                tf.write(code)
                tmp = tf.name
            try:
                p = subprocess.run(['lake','env','lean',tmp], cwd=args.project_dir, capture_output=True, text=True, timeout=args.timeout)
                body_ms = int((time.monotonic()-t1)*1000)
                outtxt = (p.stdout or '') + '\n' + (p.stderr or '')
                _code_sorry = bool(re.search(r'\b(sorry|admit)\b', code.lower()))
                _out_sorry = 'sorry' in outtxt.lower()
                if p.returncode == 0 and _code_sorry:
                    status, cause, err = STATUS_SORRY, 'sorry', 'sorry present'
                elif p.returncode == 0 and _out_sorry:
                    status, cause, err = STATUS_SORRY, 'sorry', 'sorry present (declaration uses sorry)'
                elif p.returncode == 0:
                    status, cause, err = STATUS_OK, None, None
                else:
                    if 'sorry' in outtxt.lower() and 'error' not in outtxt.lower():
                        status, cause, err = STATUS_SORRY, 'sorry', outtxt[:500]
                    else:
                        status, cause, err = STATUS_ELAB_ERROR, 'lean_error_message', outtxt[:500]
            finally:
                try: os.unlink(tmp)
                except Exception: pass
        except subprocess.TimeoutExpired:
            body_ms = int((time.monotonic()-t1)*1000)
            status, cause, err = STATUS_TIMEOUT, 'timeout', f'timeout after {args.timeout}s'
        except Exception as e:
            body_ms = int((time.monotonic()-t1)*1000)
            status, cause, err = STATUS_INFRA_ERROR, 'serial_runner_error', str(e)
        rec = {
            'schema_version': SCHEMA_VERSION,
            'id': it.get('id'), 'path': it.get('path'),
            'status': status, 'likely_cause': cause,
            'body_ms': body_ms, 'header_ms': 0, 'queue_ms': 0, 'total_ms': body_ms,
            'wall_ms': body_ms,
            'peak_rss_mb': None, 'rss_method': 'unavailable',
            'cache': {'reuse': False}, 'error': err, 'detail': err,
            'messages': None, 'diagnostics': {'runner':'serial_lake_env_lean'},
            'oom_available': None, 'recovered': False, 'attempts': 1,
        }
        counts[status] = counts.get(status,0)+1
        out.write(json.dumps(rec, ensure_ascii=False) + '\n'); out.flush()
    summary = {'schema_version':SCHEMA_VERSION,'runner':'serial','total':len(items),'counts':counts,'wall_s':round(time.monotonic()-t0,3)}
    print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)
    return 0

def cmd_report_speedup(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog='kimina_batch.py report-speedup')
    ap.add_argument('--serial', required=True, help='serial results JSONL')
    ap.add_argument('--parallel', required=True, help='parallel results JSONL')
    args = ap.parse_args(argv)
    def load(p):
        rows=[]
        for line in open(p):
            line=line.strip()
            if not line: continue
            rows.append(json.loads(line))
        return rows
    s=load(args.serial); par=load(args.parallel)
    def stat(rows, key):
        vals=[r.get(key) for r in rows if isinstance(r.get(key),(int,float))]
        vals.sort()
        if not vals: return None
        mid=len(vals)//2
        med=vals[mid] if len(vals)%2==1 else 0.5*(vals[mid-1]+vals[mid])
        return {'n':len(vals),'sum':sum(vals),'median':med,'mean':sum(vals)/len(vals)}
    ss=stat(s,'total_ms') or stat(s,'wall_ms')
    ps=stat(par,'total_ms') or stat(par,'wall_ms')
    pb=stat(par,'body_ms')
    out={
        'serial_total_ms': ss,
        'parallel_total_ms': ps,
        'parallel_body_ms': pb,
        'speedup_total_sum': (ss['sum']/ps['sum']) if ss and ps and ps['sum'] else None,
        'speedup_total_median': (ss['median']/ps['median']) if ss and ps and ps['median'] else None,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0

def main():
    global OOM_AVAILABLE, RSS_METHOD_DEFAULT
    ap = argparse.ArgumentParser(description="Kimina batch wrapper (status/budget/priority/early-abort/JSONL)")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--input", required=True, help="JSONL with {id,code,path?,priority?,reuse?}")
    ap.add_argument("--out", default="-")
    ap.add_argument("--timeout", type=float, default=30.0, help="per-snippet timeout (s)")
    ap.add_argument("--global-wall-secs", type=float, default=None)
    ap.add_argument("--order", choices=["fifo","priority","longest-first","shortest-first"], default="fifo")
    ap.add_argument("--early-abort", action="store_true")
    ap.add_argument("--batch-size", type=int, default=8)
    ap.add_argument("--workers", type=int, default=None, help='alias for --batch-size (dispatch concurrency per request; Kimina MAX_REPLS is the real parallelism)')
    ap.add_argument("--debug", action="store_true")
    ap.add_argument("--infotree", default=None)
    ap.add_argument("--repl-exe", default=os.environ.get("KIMINA_REPL_EXE", REPL_EXE_DEFAULT), help="REPL binary path for best-effort peak RSS sampling (Linux /proc)")
    ap.add_argument("--no-rss", action="store_true", help="disable peak RSS sampling")
    ap.add_argument("--rss-method", choices=["unavailable","vmrss"], default=("vmrss" if sys.platform.startswith("linux") else "unavailable"), help="Default vmrss on Linux (best-effort /proc VmRSS peak sampling), unavailable otherwise.")
    ap.add_argument("--reject-eval", action="store_true", help="best-effort heuristic; reject candidates containing #eval/#run_cmd/native_decide/unsafe/IO.Process (off by default)")
    ap.add_argument("--max-retries", type=int, default=1, help="transient failures get exactly one retry when >=1 (0 disables); deterministic results are never retried")
    ap.add_argument("--restart-on-crash", action=argparse.BooleanOptionalAction, default=True)
    ap.add_argument("--server-restart-cmd", default=None)
    ap.add_argument("--project-dir", default=None, help="Lean project root for import preflight (resolve .olean/.lean)")
    ap.add_argument("--on-missing", choices=["fail","skip","build"], default="skip", help="Preflight action for missing imports: skip=mark module_not_found, fail=stop before dispatch, build=pass through (caller builds)")
    ap.add_argument("--preflight-report", default=None, help="Write preflight JSON report to this path (default: <out>.preflight.json when --out is a file)")
    ap.add_argument("--no-preflight", action="store_true", help="Disable import preflight even if --project-dir is set")
    ap.add_argument("--warmup", action="store_true", help="Run one untimed warmup pass (populate REPL caches) then a timed pass")
    ap.add_argument("--dedupe", action=argparse.BooleanOptionalAction, default=True, help="Content-hash dedupe, default on: one record per unique normalized hash, duplicates listed on primary record (--no-dedupe disables)")
    ap.add_argument("--rss-watchdog", action=argparse.BooleanOptionalAction, default=True, help="RSS watchdog between batches (never mid-request); per-REPL recycle is done by patched Kimina on release, wrapper restart-cmd recycle needs --server-restart-cmd")
    ap.add_argument("--recycle-log", default=os.environ.get('KIMINA_RECYCLE_LOG') or 'test/recycle.log', help="Append recycle events here (JSONL)")
    ap.add_argument("--per-repl-budget", default=os.environ.get('LEAN_SERVER_MAX_REPL_MEM') or os.environ.get('MAX_REPL_MEM') or '12G', help="Per-REPL memory budget for RSS watchdog threshold (e.g. 8G, 512M; suffix required)")
    ap.add_argument("--group-by-header", action=argparse.BooleanOptionalAction, default=True, help="Group files with identical import headers consecutively (default on)")
    args = ap.parse_args()

    if args.workers is not None:
        args.batch_size = args.workers
    OOM_AVAILABLE = os.environ.get('KIMINA_OOM_PATCH') == '1'
    if os.environ.get('KIMINA_OOM_PATCH') == '0':
        OOM_AVAILABLE = False
    if OOM_AVAILABLE is False:
        print('WARNING: KIMINA_OOM_PATCH not set to 1. OOM may surface as infra_error depending on upstream.', file=sys.stderr)
    # Fix 2(a): memory/risk warning (best-effort)
    try:
        mem_kb = None
        for line in open('/proc/meminfo'):
            if line.startswith('MemTotal:'):
                mem_kb = int(line.split()[1]); break
        if mem_kb:
            phys_gb = mem_kb / (1024*1024)
            num_repls = int(os.environ.get('LEAN_SERVER_MAX_REPLS') or os.environ.get('MAX_REPLS') or '4')
            est = num_repls * 3.5
            if est > 0.8 * phys_gb:
                print(f'WARNING: {num_repls} REPLs x 3.5GB ~= {est:.1f}GB > {0.8*phys_gb:.1f}GB physical ({phys_gb:.1f}GB). Expect swap/OOM; reduce --workers/MAX_REPLS or use a larger machine. Recommended MAX_REPL_MEM >= 32G per REPL for Mathlib; scale down REPL count on small RAM.', file=sys.stderr)
    except Exception:
        pass

    items = order_items(load_items(args.input), args.order)
    preflight_report = None
    if args.project_dir and not args.no_preflight:
        items, preflight_report = preflight_items(items, args.project_dir, args.on_missing)
    else:
        # still produce lightweight report when project-dir given? no
        _, preflight_report = preflight_items(items, None, args.on_missing)
    # Fix 1: content-hash dedupe (default on). One record per unique normalized
    # hash; primary record carries duplicates:[ids]. Load-error/empty items are
    # never folded (each keeps its own honest input_load_error record).
    raw_count = len(items)
    dedupe_stats = {"enabled": bool(getattr(args, 'dedupe', True)), "raw": raw_count, "unique": raw_count, "deduped": 0}
    if getattr(args, 'dedupe', True):
        primaries = {}
        kept = []
        for it in items:
            code = it.get('code') if isinstance(it.get('code'), str) else ''
            if it.get('_load_error') or code.strip() == '':
                kept.append(it)
                continue
            h = content_hash_normalized(code)
            if h in primaries:
                primaries[h].setdefault('_duplicates', []).append(it.get('id'))
                dedupe_stats["deduped"] += 1
            else:
                it['_content_hash'] = h
                it['_duplicates'] = []
                primaries[h] = it
                kept.append(it)
        items = kept
        dedupe_stats["unique"] = len(items)
    # Effective retry budget: exactly one retry for transient, zero otherwise.
    max_retries_eff = effective_max_retries(args.max_retries)

    # Fix 5: group by header (default on, fifo only) - grouping must never
    # silently override an explicit --order (priority/longest-first/...).
    if getattr(args, 'group_by_header', True) and args.order != 'fifo':
        print(f'WARNING: --group-by-header disabled for --order {args.order} (explicit order wins)', file=sys.stderr)
    if getattr(args, 'group_by_header', True) and args.order == 'fifo':
        def _header_key(it):
            code = it.get('code') if isinstance(it.get('code'), str) else ''
            imps = parse_imports(code)
            return '\n'.join(imps)
        groups = {}
        order = []
        for it in items:
            k = _header_key(it)
            if k not in groups:
                groups[k] = []
                order.append(k)
            groups[k].append(it)
        # largest groups first; within a group, ascending line count (largest
        # last, so the shared warmed header executes the tail file last).
        order = sorted(order, key=lambda k: (-len(groups[k]), order.index(k)))
        for k in order:
            groups[k] = sorted(groups[k], key=lambda it: (len((it.get('code') or '').splitlines()), str(it.get('id', ''))))
        items = [it for k in order for it in groups[k]]

    out_path = args.out
    # write preflight report
    preflight_path = args.preflight_report
    if preflight_path is None and out_path and out_path != '-':
        preflight_path = out_path + '.preflight.json'
    if preflight_path and preflight_report is not None:
        try:
            pathlib.Path(preflight_path).write_text(json.dumps(preflight_report, ensure_ascii=False, indent=2) + "\n")
        except Exception as e:
            print(f'WARNING: failed to write preflight report: {e}', file=sys.stderr)
    if args.on_missing == 'fail' and preflight_report and (preflight_report.get('missing_in_repo',0) + preflight_report.get('missing_external',0) > 0):
        print(json.dumps({'error':'preflight_missing_imports','missing_in_repo':preflight_report.get('missing_in_repo',0),'missing_external':preflight_report.get('missing_external',0),'report':preflight_path}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)

    # Fix 6: warmup pass (untimed) - populate REPL caches, discard results
    warmup_wall_s = None
    if getattr(args, 'warmup', False):
        t_w = time.monotonic()
        warm_cmd = [sys.executable, os.path.abspath(__file__)] + [a for a in sys.argv[1:] if a != '--warmup']
        # force output to /dev/null and no preflight report rewrite noise
        # replace --out value
        def _replace_arg(argv, name, value):
            outv = list(argv)
            for i,a in enumerate(outv):
                if a == name and i+1 < len(outv):
                    outv[i+1] = value
                    return outv
            return outv + [name, value]
        warm_cmd = _replace_arg(warm_cmd, '--out', os.devnull)
        warm_cmd = warm_cmd + ['--no-preflight']
        try:
            subprocess.run(warm_cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=max(600, int(args.timeout)*max(1,len(items))))
        except Exception as e:
            print(f'WARNING: warmup pass failed: {e}', file=sys.stderr)
        warmup_wall_s = round(time.monotonic() - t_w, 3)
        print(json.dumps({'event':'warmup_done','wall_s':warmup_wall_s}, ensure_ascii=False), file=sys.stderr)

    out = sys.stdout if out_path == "-" else open(out_path, "w")
    t_start = time.monotonic()
    aborted = False
    abort_reason = None
    counts: dict[str, int] = {}

    def elapsed():
        return time.monotonic() - t_start

    emitted_records = []

    def emit(rec):
        counts[rec["status"]] = counts.get(rec["status"], 0) + 1
        emitted_records.append(rec)
        out.write(json.dumps(rec, ensure_ascii=False) + "\n")
        out.flush()

    def budget_left():
        if args.global_wall_secs is None:
            return None
        return args.global_wall_secs - elapsed()

    def budget_exceeded():
        rem = budget_left()
        return rem is not None and rem <= 0

    def do_restart(reason):
        if args.restart_on_crash and args.server_restart_cmd:
            print(f'INFO: pool suspect ({reason}); running restart cmd', file=sys.stderr)
            rc = os.system(args.server_restart_cmd)
            if rc != 0:
                return False
            try:
                _wait_health(args.base, timeout_s=15.0)
                return True
            except Exception as e:
                print(f'WARNING: restart cmd succeeded but health poll failed ({e}); reporting restart failure', file=sys.stderr)
                return False
        return False

    def should_retry(rec, attempts_done):
        # Deterministic: never. Transient: exactly one retry (attempts_done < 1).
        return is_transient_record(rec) and attempts_done < max_retries_eff

    # RSS watchdog (Fix 2): sampled only between batches, never mid-request.
    # Per-REPL recycle on release is performed by patched Kimina
    # (patches/kimina-rss-watchdog.patch, logs to --recycle-log). When the
    # operator supplies --server-restart-cmd, the wrapper additionally
    # recycles the whole server between batches if a REPL exceeds
    # 0.8 * per-REPL budget, then warms the next header. Without a restart
    # command the wrapper cannot restart an external server and does not
    # pretend to: it relies on the server-side patch.
    recycle_count = 0
    try:
        per_repl_budget_mb = parse_mem_mb(args.per_repl_budget)
    except Exception as _budget_e:
        per_repl_budget_mb = None
        print(f'WARNING: --per-repl-budget unparsable ({_budget_e}); RSS watchdog budget disabled', file=sys.stderr)

    def maybe_recycle_between_batches(next_items):
        nonlocal recycle_count
        if not getattr(args, 'rss_watchdog', True):
            return
        if not args.server_restart_cmd or not per_repl_budget_mb:
            return
        for pid in _repl_pids(args.repl_exe):
            kb = _read_vmrss_kb(pid)
            rss_mb = round(kb / 1024.0, 2) if kb else None
            if rss_exceeds(rss_mb, per_repl_budget_mb):
                ok = do_restart(f"rss_watchdog pid={pid} rss_mb={rss_mb}")
                _append_recycle_log(args.recycle_log, {"event": "recycle" if ok else "recycle_failed", "pid": pid, "rss_mb": rss_mb, "budget_mb": per_repl_budget_mb, "fraction": 0.8, "scope": "wrapper_server_restart_between_batches"})
                if ok:
                    recycle_count += 1
                    try:
                        nxt = next_items[0] if next_items else {}
                        imps = parse_imports(nxt.get('code') or '') if isinstance(nxt, dict) else []
                        warm_code = "\n".join(f"import {m}" for m in imps) + "\ndef _kimbatch_warm : Nat := 1\n"
                        call_server(args.base, {"snippets": [{"id": "__warm__", "code": warm_code, "reuse": False}], "timeout": max(5, args.timeout), "reuse": False, "max_retries": 0}, timeout_s=max(30, args.timeout + 30))
                    except Exception:
                        pass
                break

    # Build work list with stable index for duplicate-id safety
    work = []
    for idx, it in enumerate(items):
        it2 = dict(it)
        it2["_idx"] = idx
        work.append(it2)

    i = 0
    while i < len(work):
        if budget_exceeded():
            for r in work[i:]:
                emit(normalize_item(r, None, status_override=STATUS_BUDGET_EXCEEDED, err_override="global wall budget exceeded", cause_override="global_wall_budget", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
            aborted = True
            abort_reason = "budget_exceeded"
            break

        batch = work[i:i+max(1, args.batch_size)]
        i += len(batch)

        # Pre-validate / reject locally (no server call)
        to_send = []
        abort_now = False
        for it in batch:
            if budget_exceeded():
                emit(normalize_item(it, None, status_override=STATUS_BUDGET_EXCEEDED, err_override="global wall budget exceeded", cause_override="global_wall_budget", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                abort_reason = "budget_exceeded"
                aborted = True
                abort_now = True
                continue
            if it.get('_dedupe_of'):
                emit(normalize_item(it, None, status_override=STATUS_ABORTED, err_override=f"deduped: identical code to {it.get('_dedupe_of')}", cause_override="duplicate_code_deduped", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                continue
            if it.get("_preflight_skip") and args.on_missing == 'skip':
                missing = it.get('_missing_modules') or []
                cls = it.get('_preflight_class') or 'missing_external'
                emit(normalize_item(it, None, status_override=STATUS_MODULE_NOT_FOUND, err_override=f"module_not_found: {','.join(missing) if missing else 'unknown'}", cause_override=cls, rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=1))
                if args.early_abort:
                    aborted = True
                    abort_reason = "early_abort"
                    rest = list(to_send) + [x for x in batch[batch.index(it)+1:]] + work[i:]
                    for r in rest:
                        emit(normalize_item(r, None, status_override=STATUS_ABORTED, err_override="aborted due to prior failure (not checked)", cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                    work = []
                    to_send = []
                    abort_now = True
                    break
                continue
            load_err = it.get("_load_error")
            if load_err:
                emit(normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override=f"input load error: {load_err}", cause_override="input_load_error", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                if args.early_abort:
                    aborted = True
                    abort_reason = "early_abort"
                    rest = list(to_send) + [x for x in batch[batch.index(it)+1:]] + work[i:]
                    for r in rest:
                        emit(normalize_item(r, None, status_override=STATUS_ABORTED, err_override="aborted due to prior failure (not checked)", cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                    work = []
                    to_send = []
                    abort_now = True
                    break
                continue
            code = it.get("code", "")
            if not isinstance(code, str) or code.strip() == "":
                emit(normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override="input load error: empty_code", cause_override="input_load_error", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                if args.early_abort:
                    aborted = True
                    abort_reason = "early_abort"
                    rest = list(to_send) + [x for x in batch[batch.index(it)+1:]] + work[i:]
                    for r in rest:
                        emit(normalize_item(r, None, status_override=STATUS_ABORTED, err_override="aborted due to prior failure (not checked)", cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                    work = []
                    to_send = []
                    abort_now = True
                    break
                continue
            unsafe = unsafe_reason(code) if args.reject_eval else None
            if unsafe:
                emit(normalize_item(it, None, status_override=STATUS_UNSAFE_REJECTED, err_override=unsafe, cause_override="rejected_unsafe_token", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                if args.early_abort:
                    aborted = True
                    abort_reason = "early_abort"
                    rest = list(to_send) + [x for x in batch[batch.index(it)+1:]] + work[i:]
                    for r in rest:
                        emit(normalize_item(r, None, status_override=STATUS_ABORTED, err_override="aborted due to prior failure (not checked)", cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                    work = []
                    to_send = []
                    abort_now = True
                    break
                continue
            to_send.append(it)

        if abort_now and not to_send:
            if abort_reason == "budget_exceeded":
                for r in work[i:]:
                    emit(normalize_item(r, None, status_override=STATUS_BUDGET_EXCEEDED, err_override="global wall budget exceeded", cause_override="global_wall_budget", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
            break
        if not to_send:
            continue
        if budget_exceeded():
            for r in to_send + work[i:]:
                emit(normalize_item(r, None, status_override=STATUS_BUDGET_EXCEEDED, err_override="global wall budget exceeded", cause_override="global_wall_budget", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
            aborted = True
            abort_reason = "budget_exceeded"
            break

        _batch_ready_at = time.monotonic()
        maybe_recycle_between_batches(to_send)
        # Send batch with index-based ids to avoid duplicate-id collision
        # queue_ms = local wait since this batch became ready (recycle warm),
        # NOT elapsed-since-start (which inflated with every batch).
        batch_queue_ms = int((time.monotonic() - _batch_ready_at) * 1000)
        snippets = []
        idx_map = {}
        for j, it in enumerate(to_send):
            sid = f"__idx_{it['_idx']}__"
            idx_map[sid] = it
            snippets.append({"id": sid, "code": it.get("code", ""), "reuse": it.get("reuse", True)})

        attempts = 0
        # Multi-item batches are NOT whole-batch retried: the per-item
        # fallback below is their single retry. Single-item batches may
        # transport-retry once (that is their one retry).
        max_attempts = 1 if len(to_send) > 1 else 1 + max_retries_eff
        res = None
        last_err = None
        rss_method = args.rss_method if not args.no_rss else 'unavailable'
        while attempts < max_attempts:
            attempts += 1
            body = {"snippets": snippets, "timeout": max(5, args.timeout), "infotree_type": args.infotree, "debug": bool(args.debug), "reuse": all(bool(it.get("reuse", True)) for it in to_send), "max_retries": 0, "repl_exe": (None if args.no_rss else args.repl_exe), "rss_method": args.rss_method}
            res, last_err = call_server(args.base, body, timeout_s=max(30, args.timeout + 30))
            if last_err is None and res and isinstance(res.get("results"), list):
                rss_method = res.get("_rss_method") or rss_method or 'unavailable'
                break
            if attempts < max_attempts:
                do_restart(last_err or "batch_request_failed")
                continue

        # process results
        if last_err is not None or not res or not isinstance(res.get("results"), list):
            # Poison-batch isolation: on batch transport failure, fall back to per-snippet checks
            # so one bad snippet doesn't mark healthy siblings as infra_error.
            if len(to_send) > 1 and max_retries_eff >= 1:
                per_item = []
                all_failed = True
                for it in to_send:
                    sid = f"__idx_{it['_idx']}__"
                    body1 = {"snippets": [{"id": sid, "code": it.get("code", ""), "reuse": bool(it.get("reuse", True))}], "timeout": max(5, args.timeout), "infotree_type": args.infotree, "debug": bool(args.debug), "reuse": bool(it.get("reuse", True)), "max_retries": 0, "repl_exe": (None if args.no_rss else args.repl_exe), "rss_method": args.rss_method}
                    r1, e1 = call_server(args.base, body1, timeout_s=max(30, args.timeout + 30))
                    per_item.append((it, sid, r1, e1))
                    if e1 is None and r1 and isinstance(r1.get("results"), list):
                        all_failed = False
                if all_failed:
                    # genuine server/batch failure (not a single poison snippet)
                    for it in to_send:
                        emit(normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override=f"batch request failed: {last_err}", cause_override=likely_cause(str(last_err), None), rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=2))
                        if args.early_abort:
                            aborted = True
                            abort_reason = "early_abort"
                            rest = [x for x in to_send[to_send.index(it)+1:]] + work[i:]
                            for r in rest:
                                emit(normalize_item(r, None, status_override=STATUS_ABORTED, err_override="aborted due to prior failure (not checked)", cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                            work = []
                            break
                    if aborted:
                        break
                    continue
                # Mixed outcome: emit per-item results (isolated)
                for it, sid, r1, e1 in per_item:
                    if e1 is not None or not r1 or not isinstance(r1.get("results"), list):
                        rec = normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override=f"request failed after batch fallback: {e1}", cause_override=likely_cause(str(e1), None), rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=2)
                    else:
                        by1 = {str(rr.get('id')): rr for rr in r1.get('results', []) if isinstance(rr, dict) and rr.get('id') is not None}
                        resp1 = by1.get(sid)
                        rec = normalize_item(it, resp1, status_override=(STATUS_INFRA_ERROR if resp1 is None else None), err_override=("missing result from server" if resp1 is None else None), cause_override=("missing_result" if resp1 is None else None), rss_method=(r1.get('_rss_method') or rss_method or 'unavailable'), oom_available=OOM_AVAILABLE, recovered=False, attempts=1, peak_rss_mb=r1.get('_peak_rss_mb'), queue_ms=batch_queue_ms, header_ms_batch=r1.get('_header_ms'))
                    emit(rec)
                    if args.early_abort and rec["status"] != STATUS_OK:
                        aborted = True
                        abort_reason = "early_abort"
                        rest = [x for x in to_send[to_send.index(it)+1:]] + work[i:]
                        for r in rest:
                            emit(normalize_item(r, None, status_override=STATUS_ABORTED, err_override="aborted due to prior failure (not checked)", cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                        work = []
                        break
                if aborted:
                    break
                continue
            # single-item batch: keep original behavior
            for it in to_send:
                emit(normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override=f"batch request failed: {last_err}", cause_override=likely_cause(str(last_err), None), rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=attempts))
                if args.early_abort:
                    aborted = True
                    abort_reason = "early_abort"
                    rest = [x for x in to_send[to_send.index(it)+1:]] + work[i:]
                    for r in rest:
                        emit(normalize_item(r, None, status_override=STATUS_ABORTED, err_override="aborted due to prior failure (not checked)", cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                    work = []
                    break
            if aborted:
                break
            continue

        # map results by returned id
        results_by_sid = {}
        for rr in res.get("results", []):
            if isinstance(rr, dict):
                rid = rr.get("id")
                if rid is not None:
                    results_by_sid[str(rid)] = rr

        for it in to_send:
            sid = f"__idx_{it['_idx']}__"
            resp = results_by_sid.get(sid)
            if resp is None:
                rec = normalize_item(it, None, status_override=STATUS_INFRA_ERROR, err_override="missing result from server", cause_override="missing_result", rss_method=rss_method, oom_available=OOM_AVAILABLE, recovered=False, attempts=attempts, peak_rss_mb=res.get('_peak_rss_mb'), queue_ms=batch_queue_ms, header_ms_batch=res.get('_header_ms'))
            else:
                rec = normalize_item(it, resp, rss_method=rss_method, oom_available=OOM_AVAILABLE, recovered=False, attempts=attempts, peak_rss_mb=res.get('_peak_rss_mb'), queue_ms=batch_queue_ms, header_ms_batch=res.get('_header_ms'))
                if attempts > 1 and rec.get('status') == STATUS_OK:
                    rec['recovered'] = True
                if attempts > 1 and rec.get('status') in (STATUS_ELAB_ERROR, STATUS_SORRY, STATUS_MODULE_NOT_FOUND, STATUS_UNSAFE_REJECTED):
                    # Earlier attempts failed at transport (no completed check);
                    # this deterministic result is the first completed attempt.
                    rec['attempts'] = 1

            # Per-candidate retry on suspect crash (single snippet, fresh request)
            if should_retry(rec, attempts - 1):
                cause = rec.get('likely_cause')
                do_restart(cause or rec.get('status'))
                body2 = {"snippets": [{"id": sid, "code": it.get("code", ""), "reuse": False}], "timeout": max(5, args.timeout), "infotree_type": args.infotree, "debug": bool(args.debug), "reuse": False, "max_retries": 0, "repl_exe": (None if args.no_rss else args.repl_exe), "rss_method": args.rss_method}
                res2, err2 = call_server(args.base, body2, timeout_s=max(30, args.timeout + 30))
                retried = attempts + 1
                if err2 is None and res2 and isinstance(res2.get("results"), list):
                    by2 = {str(r.get('id')): r for r in res2.get('results', []) if isinstance(r, dict) and r.get('id') is not None}
                    resp2 = by2.get(sid)
                    if resp2 is None:
                        rec['attempts'] = retried
                        rec['recovered'] = False
                        rec['likely_cause'] = rec.get('likely_cause') or 'missing_result_after_retry'
                    else:
                        rec2 = normalize_item(it, resp2, rss_method=res2.get('_rss_method') or rss_method, oom_available=OOM_AVAILABLE, recovered=False, attempts=retried, peak_rss_mb=(res2 or {}).get('_peak_rss_mb'), queue_ms=batch_queue_ms, header_ms_batch=(res2 or {}).get('_header_ms'))
                        rec2['recovered'] = (rec2['status'] == STATUS_OK)
                        rec = rec2
                else:
                    rec['attempts'] = retried
                    rec['recovered'] = False
                    rec['error'] = f"retry failed: {err2}"
                    rec['detail'] = rec['error']
                    rec['likely_cause'] = likely_cause(str(err2), None) or rec.get('likely_cause')

            emit(rec)

            if args.early_abort and rec["status"] != STATUS_OK:
                aborted = True
                abort_reason = "early_abort"
                rest = [x for x in to_send[to_send.index(it)+1:]] + work[i:]
                for r in rest:
                    emit(normalize_item(r, None, status_override=STATUS_ABORTED, err_override="aborted due to prior failure (not checked)", cause_override="early_abort", rss_method='unavailable', oom_available=OOM_AVAILABLE, recovered=False, attempts=0))
                work = []
                break
        if aborted:
            break

    _times_ms = [r.get("body_ms") for r in emitted_records if isinstance(r.get("body_ms"), (int, float))]
    _max_file_s = round(max(_times_ms) / 1000.0, 3) if _times_ms else None
    _serial_total_s = round(sum(_times_ms) / 1000.0, 3) if _times_ms else None
    _raw_ceiling = (_serial_total_s / _max_file_s) if (_serial_total_s and _max_file_s) else None
    _speedup_ceiling = round(min(float(args.batch_size), _raw_ceiling), 3) if _raw_ceiling else None
    _tail_note = (f"Wall time is bounded below by the largest single-file time (max {_max_file_s}s). "
                  f"At W={args.batch_size} workers on this sample, speedup ceiling \u2248 serial_total / max_file_time = {_speedup_ceiling}\u00d7 (W = --batch-size dispatch width; server MAX_REPLS is the real parallelism).") if _max_file_s else "Wall time is bounded below by the largest single-file time (max n/a). At W workers on this sample, speedup ceiling \u2248 serial_total / max_file_time."
    summary = {
        "schema_version": SCHEMA_VERSION,
        "total": len(items),
        "raw_count": raw_count,
        "unique_count": dedupe_stats["unique"],
        "deduped_count": dedupe_stats["deduped"],
        "dedupe": dedupe_stats,
        "max_file_s": _max_file_s,
        "serial_total_s": _serial_total_s,
        "speedup_ceiling": _speedup_ceiling,
        "tail_ceiling_note": _tail_note,
        "recycle_count": recycle_count,
        "rss_watchdog": {"enabled": bool(getattr(args, 'rss_watchdog', True)), "per_repl_budget_mb": per_repl_budget_mb, "recycle_log": args.recycle_log, "recycle_count": recycle_count, "mode": "requires_server_patch_on_release" if not args.server_restart_cmd else "server_patch_on_release+wrapper_restart_between_batches", "note": "Per-REPL recycle on release requires patches/kimina-rss-watchdog.patch on the server; wrapper restart additionally requires --server-restart-cmd. Never mid-request."},
        "retry_policy": "deterministic first-completed results (sorry/elab_error/module_not_found): attempts=1, recovered=false, never retried; unsafe_rejected (local, not dispatched): attempts=0; transient (timeout/oom/infra_error with repl_crash*/repl_killed_by_rlimit/repl_no_output*/json_decode_fail*/http_500/server_unreachable/no_available_repl/missing_result/repl_error_message/unrecognized_response_shape): exactly one retry when --max-retries>=1 (recovered=true only if final ok, attempts=2); multi-item transport failure: per-item fallback is the one retry (completed fallback result attempts=1, transport-fail attempts=2); not-checked (aborted/budget/input_load_error) attempts=0",
        "counts": counts,
        "aborted": aborted,
        "abort_reason": abort_reason,
        "wall_s": round(elapsed(), 3),
        "warmup_wall_s": warmup_wall_s,
        "rss_method": (args.rss_method if any(isinstance(r.get("peak_rss_mb"), (int, float)) for r in emitted_records) else 'unavailable'),
        "oom_available": bool(OOM_AVAILABLE),
        "status_enum_emitted": [STATUS_OK, STATUS_SORRY, STATUS_KERNEL_REJECT, STATUS_ELAB_ERROR, STATUS_TIMEOUT, STATUS_OOM, STATUS_INFRA_ERROR, STATUS_BUDGET_EXCEEDED, STATUS_ABORTED, STATUS_UNSAFE_REJECTED, STATUS_MODULE_NOT_FOUND],
        "notes": {
            "oom": "emitted on explicit OOM signal or positive-evidence no-output death (exit=-9/-6/137/rlimit_as); ambiguous no-output -> infra_error",
            "kernel_reject": "reserved/not emitted; mapped to elab_error",
            "sorry": "non-ok (includes admit)",
            "peak_rss_mb": "best-effort Linux /proc VmRSS sampling; null when unavailable",
            "timing": "body_ms=server-reported; header_ms=batch first-byte minus body_ms (clamped>=0); queue_ms=local queue wait; total_ms=queue+header+body; wall_ms deprecated alias for total_ms",
            "recovered": "true only when final status is ok after retry (attempts>1)",
            "ok_meaning": "Lean check returned no error and no sorry; does not prove requested theorem statement or audit axioms"
        }
    }
    print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)
    if out is not sys.stdout:
        out.close()


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == 'serve':
        raise SystemExit(cmd_serve(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == 'serial':
        raise SystemExit(cmd_serial(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == 'report-speedup':
        raise SystemExit(cmd_report_speedup(sys.argv[2:]))
    if len(sys.argv) > 1 and sys.argv[1] == 'check':
        sys.argv = [sys.argv[0]] + sys.argv[2:]
    main()
