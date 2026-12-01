"""Run one stage 8 measurement cell end to end.

A cell is: fixture, first build, measured mixed run under a Windows Job limit,
offline exact answers, and the EVAL-1.1 checker. The cell directory is kept
whole so a later reviewer can re-run only the checker, and the cell's one-line
verdict is copied into ``cell.json`` for aggregation.

The script refuses a non-empty output directory. Evidence that can be silently
rewritten is not evidence; rerun into a new path instead.

Usage:
    python tools/evaluation/stage8-run.py --output D:/runs/cell-01 \
        --profile hotspot --write-fraction 0.2 --workers 4 --rate 15 \
        --duration-ms 12000 --memory-mib 256 --label hotspot-20-w4
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

FIXTURE = Path(__file__).resolve().parent / "stage8-fixture.py"
ANSWERS = Path(__file__).resolve().parent / "stage8-answers.py"


def run(command, log_path, timeout):
    started = time.perf_counter()
    completed = subprocess.run([str(part) for part in command], capture_output=True,
                               text=True, errors="replace", timeout=timeout, cwd=ROOT)
    seconds = time.perf_counter() - started
    log_path.write_text((completed.stdout or "") + (completed.stderr or ""),
                        encoding="utf-8", newline="\n")
    return completed.returncode, completed.stdout or "", seconds


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def percentile_from_bins(latency, fraction):
    """Bucket bounds for a quantile; the histogram is power-of-two in ns."""
    if not latency or not int(latency.get("count", 0)):
        return None
    bins = [int(value) for value in latency["power_of_two_ns_bins"]]
    total = sum(bins)
    need = fraction * total
    seen = 0
    for index, count in enumerate(bins):
        seen += count
        if seen >= need:
            low = 0 if index == 0 else 2 ** (index - 1)
            high = 2 ** index - 1
            return {"low_ns": low, "high_ns": high}
    return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--label", default="")
    parser.add_argument("--profile", choices=("uniform", "hotspot", "burst"), default="uniform")
    parser.add_argument("--write-fraction", type=float, default=0.0)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--rate", type=float, default=15.0)
    parser.add_argument("--duration-ms", type=int, default=12000)
    parser.add_argument("--warmup-ms", type=int, default=0)
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--vectors", type=int, default=4096)
    parser.add_argument("--dimension", type=int, default=128)
    parser.add_argument("--max-delta-segments", type=int, default=2)
    parser.add_argument("--checkpoint-vectors", type=int, default=48)
    parser.add_argument("--cache-mib", type=int, default=0,
                        help="0 keeps the fixture default share of the total budget")
    parser.add_argument("--seed", type=int, default=20261129)
    parser.add_argument("--binary-dir", type=Path, default=ROOT / "build/windows/Release")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--build-limit-mib", type=int, default=512)
    parser.add_argument("--job-margin-mib", type=int, default=128)
    parser.add_argument("--timeout-seconds", type=int, default=120)
    args = parser.parse_args(argv)

    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        raise SystemExit(f"refusing to reuse a non-empty output directory: {output}")
    output.mkdir(parents=True, exist_ok=True)
    binaries = args.binary_dir.resolve()
    label = args.label or output.name

    fixture_command = [
        args.python, FIXTURE, "--output", output,
        "--profile", args.profile,
        "--write-fraction", str(args.write_fraction),
        "--workers", str(args.workers),
        "--ops-per-second", str(args.rate),
        "--duration-ms", str(args.duration_ms),
        "--warmup-ms", str(args.warmup_ms),
        "--memory-mib", str(args.memory_mib),
        "--vectors", str(args.vectors),
        "--dimension", str(args.dimension),
        "--max-delta-segments", str(args.max_delta_segments),
        "--checkpoint-vectors", str(args.checkpoint_vectors),
        "--cache-mib", str(args.cache_mib),
        "--seed", str(args.seed),
        "--run-id", label,
    ]
    code, stdout, seconds = run(fixture_command, output / "fixture.log", 600)
    if code != 0:
        raise SystemExit(f"fixture failed, see {output / 'fixture.log'}")
    fixture_line = stdout.strip().splitlines()[-1] if stdout.strip() else "{}"
    try:
        summary = json.loads(stdout[stdout.index("{"):]) if "{" in stdout else {}
    except ValueError:
        summary = {}

    code, _, build_seconds = run([
        binaries / "job_runner.exe", str(args.build_limit_mib), "300",
        output / "build-job.json", binaries / "vector_build.exe",
        "--config", output / "build.json", "--report", output / "build-report.json",
    ], output / "build.log", 600)
    if code != 0:
        raise SystemExit(f"first build failed, see {output / 'build.log'}")
    build_report = read_json(output / "build-report.json") or {}

    job_limit = args.memory_mib * 2 + args.job_margin_mib
    code, bench_stdout, bench_seconds = run([
        binaries / "job_runner.exe", str(job_limit), str(args.timeout_seconds),
        output / "job.json", binaries / "vector_bench.exe",
        "--config", output / "run-config.json", "--output", output,
        "--target", "engine", "--job-metrics", output / "job.json",
    ], output / "bench.log", args.timeout_seconds + 120)

    check_started = time.perf_counter()
    answers_code, answers_stdout, answers_seconds = run(
        [args.python, ANSWERS, "--run", output], output / "answers.log", 1800)
    check_code, check_stdout, check_seconds = run(
        [args.python, "-m", "evaluation.check", "--run", output], output / "check.log", 1800)

    counters = read_json(output / "counters.json") or {}
    bench_summary = read_json(output / "summary.json") or {}
    environment = read_json(output / "environment.json") or {}
    metrics = read_json(output / "job.json") or {}
    evaluation = read_json(output / "evaluation.json") or {}

    def counts(kind):
        return counters.get("by_type", {}).get(kind, {}) or {}

    latencies = bench_summary.get("latencies", {}) or {}
    result = {
        "label": label,
        "directory": str(output),
        "configured": {
            "profile": args.profile,
            "write_fraction": args.write_fraction,
            "workers": args.workers,
            "rate": args.rate,
            "duration_ms": args.duration_ms,
            "warmup_ms": args.warmup_ms,
            "memory_mib": args.memory_mib,
            "vectors": args.vectors,
            "dimension": args.dimension,
            "max_delta_segments": args.max_delta_segments,
            "checkpoint_vectors": args.checkpoint_vectors,
            "cache_mib": args.cache_mib,
            "seed": args.seed,
            "binary_dir": str(binaries),
        },
        "fixture": {key: summary.get(key) for key in
                    ("events", "queries", "writes", "inserts", "upserts", "write_fraction",
                     "trace_sha256", "base_sha256")} if summary else {},
        "exit_codes": {"bench": code, "answers": answers_code, "check": check_code},
        "seconds": {"build": build_seconds, "bench": bench_seconds,
                    "answers": answers_seconds, "check": check_seconds,
                    "check_total": time.perf_counter() - check_started},
        "build": {"published": build_report.get("published"),
                  "peak_commit_bytes": build_report.get("peak_commit_bytes")},
        "job": {"limit_commit_bytes": metrics.get("limit_commit_bytes"),
                "kernel_peak_job_commit_bytes": metrics.get("kernel_peak_job_commit_bytes"),
                "sampled_peak_working_set_bytes": metrics.get("sampled_peak_working_set_bytes"),
                "timed_out": metrics.get("timed_out")},
        "requests": {
            kind: {field: counts(kind).get(field)
                   for field in ("scheduled", "succeeded", "failed", "rejected", "pending",
                                 "window_completed", "window_succeeded")}
            for kind in ("query", "insert", "upsert")},
        "throughput": {"window_completed_qps": bench_summary.get("window_completed_qps"),
                       "drained_qps": bench_summary.get("drained_qps")},
        "latency_ms": {
            status: {kind: {name: percentile_from_bins(latencies.get(status, {}).get(kind), name)
                            for name in (0.5, 0.95, 0.99)}
                     for kind in ("end_to_end", "service", "queue")}
            for status in ("ok", "error", "rejected")},
        "writes": {"confirmed_per_second": sum(
            float((bench_summary.get("writes", {}).get(kind, {}) or {}).get(
                "drained_confirmed_per_second") or 0.0)
            for kind in ("insert", "upsert")) or None},
        "engine": counters.get("engine_counters", {}),
        "read_path": bench_summary.get("read_path", {}),
        # Merge backlog and maintenance outcome belong in the result: a refused
        # merge used to be indistinguishable from a policy that decided not to
        # merge at all.
        "maintenance": bench_summary.get("maintenance", {}),
        "environment": {"workers": environment.get("workers"),
                        "sample_interval_ms": environment.get("sample_interval_ms"),
                        "job_limit_commit_bytes": environment.get("job_limit_commit_bytes")},
        "evaluation": {
            "verdict": evaluation.get("verdict"),
            "recall_mean": (evaluation.get("recall_at_k") or {}).get("mean"),
            "snapshots": (evaluation.get("snapshots") or {}).get("distinct"),
            "acknowledged_writes": (evaluation.get("writes") or {}).get("acknowledged"),
            "uncertain_writes": (evaluation.get("writes") or {}).get("uncertain"),
            "diagnostic": evaluation.get("diagnostic"),
        },
        "bench_stdout": bench_stdout.strip().splitlines()[-1] if bench_stdout.strip() else "",
        "check_stdout": check_stdout.strip().splitlines()[-1] if check_stdout.strip() else "",
    }
    if fixture_line and not result["fixture"]:
        result["fixture"] = {"raw": fixture_line}
    (output / "cell.json").write_text(json.dumps(result, indent=2) + "\n",
                                      encoding="utf-8", newline="\n")

    verdict = result["evaluation"]["verdict"]
    recall = result["evaluation"]["recall_mean"]
    print(f"{label}: bench_exit={code} check_exit={check_code} verdict={verdict} "
          f"recall={recall if recall is None else round(recall, 4)} "
          f"queries={counts('query').get('succeeded')}/{counts('query').get('scheduled')} "
          f"writes={counts('insert').get('succeeded')}+{counts('upsert').get('succeeded')} "
          f"checkpoint={result['engine'].get('checkpoint_bytes_written')} "
          f"merge={result['engine'].get('merge_bytes_written')}")
    if check_code not in (0, 2):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
