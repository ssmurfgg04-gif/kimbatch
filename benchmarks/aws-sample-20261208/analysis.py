#!/usr/bin/env python3
"""Phase 4 analysis: stats, speedup, ID equality, spot-check list.

Reads parallel_results.jsonl (+ optional parallel_results_w8.jsonl),
serial_results.jsonl, sample.jsonl. Writes summary.json and summary.md.
Official serial time per file = last run_index recorded for that file.
"""
import json
import os
import pathlib
import random
import statistics
import sys
from collections import Counter

BENCH = pathlib.Path(__file__).resolve().parent


def load_jsonl(path):
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]


def pct(sorted_vals, q):
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac


def dist(vals):
    v = sorted(vals)
    return {
        "n": len(v),
        "median": round(statistics.median(v), 3) if v else None,
        "mean": round(statistics.mean(v), 3) if v else None,
        "p90": round(pct(v, 0.90), 3) if v else None,
        "p99": round(pct(v, 0.99), 3) if v else None,
        "max": round(max(v), 3) if v else None,
        "min": round(min(v), 3) if v else None,
    }


def main() -> int:
    sample = load_jsonl(BENCH / os.environ.get("SAMPLE_JSONL", "sample.jsonl"))
    sample_ids = [r["id"] for r in sample]
    par = load_jsonl(BENCH / "parallel_results.jsonl")
    par_ids = [r.get("id") for r in par]
    # serial: official = last run per file
    serial_rows = load_jsonl(BENCH / "serial_results.jsonl")
    serial_official = {}
    for r in serial_rows:
        serial_official[r["file"]] = r  # rows appended in run order; last wins
    # map serial rel (relative to lean/) back to sample id (repo-relative lean/...)
    serial_by_id = {}
    for rel, r in serial_official.items():
        serial_by_id["lean/" + rel] = r

    id_equal = set(par_ids) == set(sample_ids) and len(par_ids) == len(sample_ids)
    missing = sorted(set(sample_ids) - set(par_ids))
    extra = sorted(set(par_ids) - set(sample_ids))

    par_times = [float(r["wall_ms"]) / 1000.0 for r in par if r.get("wall_ms") is not None]
    statuses = Counter(r.get("status") for r in par)
    recovered = sum(1 for r in par if r.get("recovered") or (r.get("attempts") or 1) > 1)
    serial_times = [r["seconds"] for r in serial_by_id.values()]
    serial_total = round(sum(serial_times), 3)

    par_wall = None
    wp = BENCH / "parallel_wall.txt"
    if wp.exists():
        try:
            par_wall = float(wp.read_text().strip())
        except Exception:
            par_wall = None
    # fallback: sum of per-file wall_s is CPU-ish, not wall; only use file value
    speedup = round(serial_total / par_wall, 3) if (par_wall and serial_total) else None

    w8 = load_jsonl(BENCH / "parallel_results_w8.jsonl")
    w8_wall = None
    wp8 = BENCH / "parallel_wall_w8.txt"
    if wp8.exists():
        try:
            w8_wall = float(wp8.read_text().strip())
        except Exception:
            pass
    speedup8 = round(serial_total / w8_wall, 3) if (w8_wall and serial_total) else None

    # spot-check: 10 random ok records (fixed seed), cross-ref serial exit
    ok_records = [r for r in par if r.get("status") == "ok"]
    rng = random.Random(20261208)
    spot = rng.sample(ok_records, min(10, len(ok_records))) if ok_records else []
    spot_rows = []
    for r in spot:
        s = serial_by_id.get(r.get("id"))
        spot_rows.append(
            {
                "id": r.get("id"),
                "wall_ms": r.get("wall_ms"),
                "attempts": r.get("attempts"),
                "serial_exit": (s or {}).get("exit_code"),
                "serial_seconds": (s or {}).get("seconds"),
            }
        )

    summary = {
        "id_set_equal": id_equal,
        "missing_ids": missing,
        "extra_ids": extra,
        "parallel_per_file_wall_s": dist(par_times),
        "parallel_wall_seconds": par_wall,
        "serial_per_file_seconds": dist(serial_times),
        "serial_total_seconds": serial_total,
        "speedup_workers4": speedup,
        "speedup_workers8": speedup8,
        "parallel_wall_w8_seconds": w8_wall,
        "status_distribution": dict(statuses),
        "status_distribution_w8": dict(Counter(r.get("status") for r in w8)),
        "recovery_count": recovered,
        "n_parallel_records": len(par),
        "n_serial_files": len(serial_by_id),
        "spot_check_ok": spot_rows,
        "projection_core_hours_162170_mean": round(162170 * (statistics.mean(par_times) if par_times else 0) / 3600, 2),
    }
    (BENCH / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")

    md = []
    md.append("# Stratified sample benchmark summary (local T480 run)")
    md.append("")
    md.append(f"- ID-set equality (sample vs parallel results): {id_equal} (missing={len(missing)}, extra={len(extra)})")
    d = summary["parallel_per_file_wall_s"]
    md.append(f"- Parallel per-file wall_s: median {d['median']}, mean {d['mean']}, P90 {d['p90']}, P99 {d['p99']}, max {d['max']}, n={d['n']}")
    sd = summary["serial_per_file_seconds"]
    md.append(f"- Serial per-file seconds (official=last run): median {sd['median']}, mean {sd['mean']}, P90 {sd['p90']}, P99 {sd['p99']}, max {sd['max']}, n={sd['n']}")
    md.append(f"- Serial total: {serial_total}s; parallel wall (workers 4): {par_wall}s; speedup: {speedup}")
    if w8:
        md.append(f"- Workers 8 parallel wall: {w8_wall}s; speedup vs serial: {speedup8}")
    md.append(f"- Status distribution (workers 4): {dict(statuses)}")
    md.append(f"- Recovery count (recovered or attempts>1): {recovered}")
    md.append(f"- Projection 162,170 x mean(parallel wall_s)/3600 = {summary['projection_core_hours_162170_mean']} core-hours (tail-dominated; sample cannot resolve extreme tail)")
    md.append("")
    md.append("## Spot-check of ok records (seed 20261208; serial exit cross-ref)")
    for r in spot_rows:
        md.append(f"- {r['id']} wall_ms={r['wall_ms']} attempts={r['attempts']} serial_exit={r['serial_exit']} serial_s={r['serial_seconds']}")
    (BENCH / "summary.md").write_text("\n".join(md) + "\n")
    print(json.dumps(summary, indent=2)[:3000])
    return 0 if id_equal else 2


if __name__ == "__main__":
    sys.exit(main())
