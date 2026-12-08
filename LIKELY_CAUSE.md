# likely_cause (schema_version 1.0.0)

`likely_cause` is a **stable, public** field for actionability (especially for `infra_error`/`oom`). Values:

| likely_cause | meaning |
|---|---|
| `timeout` | Kimina reported per-snippet timeout |
| `repl_crash_after_large_alloc_or_oom_signal` | Explicit OOM/RLIMIT/signal-9/no-output-after-kill signal observed (local patched server) |
| `json_decode_fail_or_repl_died` | REPL produced no/invalid JSON; process likely died (unpatched may surface as http_500) |
| `http_500` | Kimina HTTP 500 (common for unpatched REPL crash/OOM) |
| `server_unreachable` | Connection refused / URL open error |
| `no_available_repl` | Kimina reported no available REPL |
| `missing_result` | Server response missing a requested snippet id |
| `unrecognized_response_shape` | No error but payload not recognized as ok |
| `lean_error_message` | Lean error message present |
| `sorry` | sorry/admit present |
| `kernel_marker_reserved_as_elab_error` | Kernel-like marker seen but mapped to elab_error (reserved) |
| `budget_exceeded` | global wall budget exceeded |
| `early_abort` | aborted due to earlier failure |
| `unsafe_rejected` | blocked by `--reject-eval` heuristic |
| `infra_error_unclassified` | infra error with no known pattern |

Do not parse `error` strings for control flow when `likely_cause` is present; treat new unknown values as opaque.
