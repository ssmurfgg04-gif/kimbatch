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
- `rss_method`: `unavailable` (default) or `vmrss` (best-effort Linux `/proc` sampling)
- `oom_available`: operator-declared (`KIMINA_OOM_PATCH=1`); not auto-probed
- `recovered`: `true` **only when the final status is `ok` after a retry** (`attempts > 1`). A retried non-ok stays `false`.
- `attempts`: number of attempts made (0 for locally-rejected/not-checked records such as `budget_exceeded` / `aborted` / input-load errors)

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
