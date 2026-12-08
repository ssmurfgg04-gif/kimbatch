# likely_cause tokens (stable)

- `sorry` — candidate contains `sorry`/`admit` (incomplete proof; non-ok).
- `lean_error_message` — Lean reported an error (elaboration/type/tactic).
- `kernel_marker_reserved_as_elab_error` — kernel-like marker observed; reserved mapping (reported as `elab_error`).
- `timeout` — per-snippet timeout / cancellation.
- `repl_crash_after_large_alloc_or_oom_signal` — explicit OOM/alloc/RLIMIT signal.
- `repl_no_output_likely_oom` — REPL produced no output with positive OOM/kill evidence (`exit=-9/-6/137/rlimit_as`).
- `repl_killed_by_rlimit` — explicit RLIMIT_AS/OOM kill signal (e.g. exit 134/137/SIGABRT/SIGKILL).
- `missing_in_repo` / `missing_external` — preflight import resolution (module not found on search path); deterministic, no retry.
- `repl_no_output_exit` — REPL produced no output but exit is ambiguous (`exit=None`/unknown); classified as infra_error (not falsely labeled oom).
- `json_decode_fail_or_repl_died` — server returned non-JSON / transport decode failure.
- `http_500` — server returned HTTP 500.
- `no_available_repl` — pool exhausted / no REPL available.
- `server_unreachable` — connection/transport failure.
- `batch_request_failed:<...>` / retry detail — batch call failed.
- `input_load_error` — bad/invalid input record (invalid JSON, non-object, missing/invalid code/id/priority, duplicate id, empty code). Not checked.
- `missing_result` / `missing_result_after_retry` — server response missing the candidate result.
- `unrecognized_response_shape` / `missing_response` / `repl_error_message` — response not a valid Lean CommandResponse-shaped success.
- `global_wall_budget` — global wall budget exceeded before check.
- `early_abort` — not checked because a prior failure triggered early abort.
- `rejected_unsafe_token` — rejected locally by `--reject-eval` heuristic (not a sandbox). 

Classification is best-effort; status is authoritative. `ok` means no Lean error/sorry, not "proves intended statement".