#!/usr/bin/env python3
"""Serial baseline: lake env lean per sampled file, one at a time.

Reads sample_files.txt (repo-relative paths starting with lean/).
Runs in the corpus lean/ project dir with the path relative to it.
If a first run succeeds but takes >30s, it is run once more and the
second time is the official one (import/OS-cache warm-up rule).
Appends one JSON object per invocation to serial_results.jsonl.
"""
import json
import os
import pathlib
import subprocess
import sys
import time

BENCH = pathlib.Path(__file__).resolve().parent
PROJ = pathlib.Path("/home/ryioshi/kimbatch-bench/openai-math/lean")
LAKE = str(pathlib.Path.home() / ".elan/bin/lake")
OUT = BENCH / "serial_results.jsonl"
RERUN_THRESHOLD_S = 30.0


def run_once(rel_to_proj: str, run_index: int, fout) -> dict:
    cmd = [LAKE, "env", "lean", rel_to_proj]
    t0 = time.perf_counter()
    try:
        p = subprocess.run(
            cmd,
            cwd=str(PROJ),
            capture_output=True,
            text=True,
            timeout=900,
        )
        rc = p.returncode
        err = (p.stderr or "")[-1500:]
        out = (p.stdout or "")[-1500:]
        timed_out = False
    except subprocess.TimeoutExpired as e:
        rc = -1
        err = f"runner timeout after 900s: {e}"
        out = ""
        timed_out = True
    seconds = round(time.perf_counter() - t0, 3)
    rec = {
        "file": rel_to_proj,
        "run_index": run_index,
        "seconds": seconds,
        "exit_code": rc,
        "timeout": timed_out,
        "official": False,
        "stderr_tail": err,
        "stdout_tail": out,
    }
    fout.write(json.dumps(rec) + "\n")
    fout.flush()
    return rec


def main() -> int:
    sample_files_name = os.environ.get("SAMPLE_FILES", "sample_files.txt")
    files = [
        l.strip()
        for l in (BENCH / sample_files_name).read_text().splitlines()
        if l.strip()
    ]
    with OUT.open("a") as fout:
        for i, f in enumerate(files, 1):
            rel = f[len("lean/"):] if f.startswith("lean/") else f
            rec = run_once(rel, 1, fout)
            official = rec
            if rec["exit_code"] == 0 and rec["seconds"] > RERUN_THRESHOLD_S:
                rec2 = run_once(rel, 2, fout)
                official = rec2
            # mark official by rewriting marker line at end is complex in append mode;
            # instead analysis treats last run per file as official. Print progress.
            print(
                f"[{i}/{len(files)}] {rel} first={rec['seconds']}s rc={rec['exit_code']}"
                + (f" second_official={official['seconds']}s" if official is not rec else ""),
                flush=True,
            )
    return 0


if __name__ == "__main__":
    sys.exit(main())
