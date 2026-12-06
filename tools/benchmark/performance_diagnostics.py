"""Describe a complete run or the durable JSONL prefix of an interrupted run."""

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import sys


NS_PER_MINUTE = 60_000_000_000
PERCENTILES = (50, 95, 99)


def jsonl_prefix(path, incomplete):
    if not path.is_file():
        incomplete.append({"file": path.name, "reason": "missing"})
        return
    with path.open("rb") as stream:
        for number, line in enumerate(stream, 1):
            if not line.endswith(b"\n"):
                incomplete.append({"file": path.name, "reason": "unterminated_line", "line": number})
                return
            yield json.loads(line)


def percentiles(values):
    values.sort()
    return {f"p{p}_ms": values[(len(values) * p + 99) // 100 - 1] / 1e6
            if values else None for p in PERCENTILES}


def latency_report(latencies):
    return {kind: {"records": len(timings["end_to_end"]),
                   **{key: percentiles(values) for key, values in timings.items()}}
            for kind, timings in sorted(latencies.items())}


def add_timing(timings, scheduled, started, completed):
    timings["end_to_end"].append(completed - scheduled)
    if started is not None:
        timings["queue"].append(started - scheduled)
        timings["api"].append(completed - started)


def collect(run):
    incomplete = []
    trace_digest = hashlib.sha256()
    trace_events = 0
    for row in jsonl_prefix(run / "trace.jsonl", incomplete):
        row.pop("run_id", None)
        trace_digest.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode("utf-8"))
        trace_digest.update(b"\n")
        trace_events += 1
    totals = defaultdict(lambda: defaultdict(list))
    windows = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    errors = defaultdict(Counter)
    for filename, default_kind in (("queries.jsonl", "query"), ("writes.jsonl", "write")):
        if default_kind == "write" and not (run / filename).exists():
            config = run / "run-config.json"
            if config.is_file() and json.loads(config.read_text(encoding="utf-8")).get(
                    "trace", {}).get("operations") == "0":
                continue
        for row in jsonl_prefix(run / filename, incomplete):
            operation = row.get("operation", default_kind)
            status = row["status"]
            issue = row.get("error")
            if issue:
                errors[operation][issue["code"]] += 1
            if status == "error" and issue and issue["code"] == "deadline_exceeded":
                status = "timeout"
            label = f"{operation}.{status}"
            scheduled = int(row["scheduled_ns"])
            started = int(row["api_start_ns"]) if row["api_start_ns"] is not None else None
            completed = int(row["completed_ns"])
            add_timing(totals[label], scheduled, started, completed)
            add_timing(windows[scheduled // NS_PER_MINUTE][label], scheduled, started, completed)

    engine_samples = defaultdict(list)
    peaks = {}
    for sample in jsonl_prefix(run / "samples.jsonl", incomplete):
        for key in ("private_bytes", "working_set_bytes", "kernel_peak_job_commit_bytes"):
            if sample[key] is not None:
                peaks[key] = max(peaks.get(key, 0), int(sample[key]))
        if "engine" in sample:
            minute = int(sample["sampled_ns"]) // NS_PER_MINUTE
            engine_samples[minute].append(sample["engine"])

    counters = ("checkpoints_completed", "compactions_completed", "maintenance_failures",
                "wal_bytes_written", "checkpoint_bytes_written", "merge_bytes_written",
                "cache_hits", "cache_misses", "prefetch_submitted", "prefetch_consumed",
                "prefetch_ready_at_demand", "background_reads_submitted")
    gauges = ("stats_collection_ns", "pending_write_count", "merge_backlog_bytes",
              "active_disk_segments", "segments_pending_reclamation",
              "pending_reclamation_graph_bytes", "merge_candidate_graph_bytes",
              "memory_accounted_bytes", "cache_resident_bytes")
    by_minute = []
    prior = {}
    for minute in sorted(windows.keys() | engine_samples.keys()):
        samples = engine_samples.get(minute, [])
        entry = {"minute": minute, "requests": latency_report(windows[minute]),
                 "engine_sample_count": len(samples)}
        if samples:
            last = samples[-1]
            entry["engine_peaks"] = {key: max(int(row[key]) for row in samples if key in row)
                                     for key in gauges if any(key in row for row in samples)}
            entry["engine_counter_increase"] = {
                key: int(last[key]) - int(prior.get(key, samples[0].get(key, last[key])))
                for key in counters if key in last}
            entry["last_engine_sample"] = last
            prior = last
        by_minute.append(entry)
    return {"scope": "Archived terminal records and resource samples",
            "incomplete_artifacts": incomplete,
            "trace_events": trace_events,
            "trace_body_sha256": trace_digest.hexdigest() if trace_events else None,
            "last_sample_peak_bytes": peaks, "requests": latency_report(totals),
            "errors_by_operation": errors, "minutes": by_minute}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        report = collect(args.run)
        with args.output.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(report, stream, indent=2)
            stream.write("\n")
    except (ValueError, KeyError, OSError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    sys.exit(main())
