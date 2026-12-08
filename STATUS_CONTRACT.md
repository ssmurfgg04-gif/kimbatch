# Status Contract (schema_version 1.0.0)

Every JSONL record emitted by `kimina_batch.py` contains:

- `schema_version`: `"1.0.0"` (bump major/minor on any enum/field change)
- `id`, `path`, `status`, `likely_cause`, `wall_ms`, `peak_rss_mb`, `cache.reuse`, `error`, `detail`, `messages`, `diagnostics`

## Emitted statuses

| status | meaning | trigger |
|---|---|---|
| `ok` | Candidate checked with no Lean errors and no `sorry`/`admit` | Kimina returns `response` with no error messages and no `sorries` |
| `sorry` | Incomplete proof (**non-ok**) | Lean warning `declaration uses 'sorry'` and/or `response.sorries` non-empty. Includes `admit`. |
| `elab_error` | Lean/elaboration/type/tactic/parse error | `response.messages` contains severity=`error` (and no stronger kernel-only marker rule applies) |
| `timeout` | Per-snippet timeout | Kimina top-level `error` contains `timed out`/`timeout` (e.g. `Lean REPL command timed out in ... seconds`) |
| `oom` | **Reserved in practice upstream; emitted only on explicit OOM signal** | Top-level error contains explicit OOM signal (`out of memory`, `bad_alloc`, `cannot allocate memory`, `signal 9`, `likely OOM`, `rlimit_as`). Upstream Kimina usually does **not** emit this; it surfaces as REPL crash/infra. Local patch (see `patches/`) makes OOM/RLIMIT_AS deaths emit an explicit signal so wrapper can classify as `oom`. |
| `infra_error` | Infrastructure / transport / server / unclassified failure | HTTP 500, connection failure, missing result, REPL crash without explicit OOM signal, unrecognized response shape |
| `budget_exceeded` | Global wall budget exhausted before dispatch | `--global-wall-secs` reached; candidate never sent |
| `aborted` | Skipped due to early abort | `--early-abort` and a previous candidate failed |
| `unsafe_rejected` | Heuristic pre-check rejection (opt-in) | `--reject-eval` and code contains blocked token (`#eval`, `#run`, `native_decide`, `unsafe`, `IO.Process`, etc.). Best-effort, not a sandbox. |

## Reserved (not emitted)

- `kernel_reject` — **reserved/future-facing, not emitted**. If explicit kernel markers appear without elab markers, wrapper currently maps to `elab_error` with `likely_cause=kernel_marker_reserved_as_elab_error`. For bucket 1 the key signal is pass/fail.

## Precedence

- Top-level timeout/OOM/infra error wins over payload.
- Else any `error`-severity Lean message => `elab_error` (even if `sorry` also present).
- Else any `sorry`/`admit` => `sorry` (non-ok).
- Else => `ok`.

## Examples

- ok: `{"status":"ok","detail":null,...}`
- sorry: `{"status":"sorry","detail":"sorry present (goal='⊢ True')",...}`
- timeout: `{"status":"timeout","error":"Lean REPL command timed out in 2.0 seconds",...}`
- oom (local patch): `{"status":"oom","likely_cause":"repl_crash_after_large_alloc_or_oom_signal","error":"REPL process produced no output (exit=-9); likely OOM killed (signal 9)",...}`
- infra (unpatched OOM): `{"status":"infra_error","likely_cause":"http_500","error":"batch request failed: HTTP Error 500: Internal Server Error",...}`
