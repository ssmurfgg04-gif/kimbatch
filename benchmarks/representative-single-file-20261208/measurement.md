# Single-file speedup evidence

**~19x per tested file.**

On `PowerBoundedUnipotent.lean`, serial `lake env lean` took `23.97s`; warmed kimbatch with `workers=4` took `1.25s`. `23.97 / 1.25 ≈ 19x`. Output `id`, `path`, `status`, `messages`, `detail`, `error` are unchanged; `status=ok`; `attempts=1`; `recovered=false`.

Scope: **per tested file, not aggregate corpus speedup.** Formula for a corpus is `sum(serial_seconds_i) / parallel_wall_seconds`. One test cannot verify workers=1 vs workers=4 scaling across files.

Raw JSONL inputs/outputs and `summary.json` are in this directory. The `23.97s` / `1.25s` wrapper wall times were printed by the test harness; per-file raw JSONL contains inner timings.
