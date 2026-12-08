# Status contract (schema_version 1.1.0)

Per-candidate JSONL record (one per line):

- `schema_version`: `"1.1.0"` (additive; 1.0.0 consumers should ignore unknown fields)
- `id`: candidate id
- `status`: one of
  - `ok` — Lean check returned no error and no `sorry` (see "ok meaning" below)
  - `sorry` — proof incomplete (`sorry`/`admit`) (**never ok**)
  - `elab_error` — Lean elaboration/type/tactic error
  - `timeout` — snippet timeout / cancellation
  - `oom` — out-of-memory / memory-limit kill (best-effort; see below)
  - `infra_error` — server/repl/transport/invalid response
  - `budget_exceeded` — global wall budget exhausted before this candidate
  - `aborted` — not checked because an earlier failure triggered `--early-abort`
  - `unsafe_rejected` — rejected locally by `--reject-eval` heuristic (not sent to server)
  - `module_not_found` — preflight: required import missing on project search path (deterministic, no retry)
- `likely_cause`: stable reason token (see `LIKELY_CAUSE.md`)
- `detail` / `error`: human detail (may be null)
- `body_ms`: server-reported per-snippet execution time (ms) when available.
- `header_ms`: batch request-send to first-response-byte minus `body_ms` (clamped >=0); null when unavailable.
- `queue_ms`: local queue wait before batch dispatch (ms); null when unavailable.
- `total_ms`: `queue_ms + header_ms + body_ms` (best-effort).
- `wall_ms`: deprecated alias for `total_ms`.
- `peak_rss_mb`: best-effort batch-level sampled peak RSS in MB (Linux /proc VmHWM/VmRSS) when `rss_method=vmrss`; null when unavailable/default. Not per-snippet.
- `rss_method`: `vmrss` (default on Linux, best-effort `/proc` sampling) or `unavailable` (other platforms / `--no-rss`)
- `oom_available`: operator-declared (`KIMINA_OOM_PATCH=1`); not auto-probed
- `recovered`: `true` **only when the final status is `ok` after a retry** (`attempts > 1`). A retried non-ok stays `false`.
- `attempts`: attempts that produced a classification for this record (transport-only failures with no completed check count as requests made, capped at 2). Deterministic first-completed results (`sorry`/`elab_error`/`module_not_found`) have `attempts=1`, `recovered=false` — deterministic results are **never retried** (a deterministic file re-sent after a deterministic result is a contract failure). Transient records (`timeout`, `oom`, `infra_error` with `repl_crash*`/`repl_killed_by_rlimit`/`repl_no_output*`/`json_decode_fail*`/`http_500`/`server_unreachable`/`no_available_repl`/`missing_result`/`repl_error_message`/`unrecognized_response_shape`) get **exactly one** retry when `--max-retries >= 1`; a recovered `ok` therefore has `attempts=2`. Multi-item transport failure: the per-item fallback is the one retry (completed fallback result `attempts=1`; fallback transport failure `attempts=2`). Not-dispatched records (`unsafe_rejected` local reject, `aborted`, `budget_exceeded`, input-load errors) have `attempts=0`.
- `content_hash`: SHA-256 of normalized code (CRLF→LF, trailing whitespace stripped) when `--dedupe` is on (default) and the record is a primary.
- `duplicates`: ids folded into this record by content-hash dedupe (primary record only; duplicates get no separate record). Run summary carries `raw_count`, `unique_count`, `deduped_count`, and `dedupe{raw,unique,deduped}`.
- Summary tail fields: `max_file_s`, `serial_total_s`, `speedup_ceiling`, `tail_ceiling_note` ("Wall time is bounded below by the largest single-file time (max Xs). At W workers on this sample, speedup ceiling ≈ serial_total / max_file_time."). Computed from `body_ms` only and capped at W = `--batch-size` dispatch width (server `MAX_REPLS` is the real parallelism).
- Summary `rss_watchdog`: `{enabled, per_repl_budget_mb, recycle_log, recycle_count, mode}`. Per-REPL recycle on release is performed by patched Kimina (`patches/kimina-rss-watchdog.patch`, RSS > 0.8 × budget, logged to `test/recycle.log`); the wrapper additionally samples between batches (never mid-request) and recycles via `--server-restart-cmd` when configured. Without those, no recycle is claimed.

## `ok` meaning (narrow)
`ok` means the Lean kernel/elaborator accepted the snippet with no error and no `sorry`. It **does not** prove the snippet proves the intended theorem statement, and it **does not** audit axioms. Axioms/statement-matching are out of scope.

## OOM classification (honest)
- `oom`: emitted on **explicit OOM signal** (e.g. patched Kimina "likely OOM killed", `bad_alloc`, `cannot allocate memory`, `rlimit_as`, signal 9/137) OR on a **positive-evidence REPL no-output death** (`exit=-9/-6/137/rlimit_as`).
- Ambiguous no-output death (`exit=None` / unknown) -> `infra_error` with `likely_cause=repl_no_output_exit` (could be OOM, timeout-kill, or other crash). This is intentional to avoid false `oom` labels.
- Upstream without patch may surface as `http_500` / `infra_error`. Non-ok + recovery is the key guarantee.

## Reserved
- `kernel_reject` is reserved/not emitted in v1.0.0 (mapped to `elab_error` with cause `kernel_marker_reserved_as_elab_error`).

## Ordering
- `--order priority` controls dispatch order only; it is never a correctness signal.
