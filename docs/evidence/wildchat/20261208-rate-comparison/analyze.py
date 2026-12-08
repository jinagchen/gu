"""Verify the four WildChat runs and derive comparison metrics from their raw logs."""

from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import struct
import sys


def read(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def rows(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines()]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def redact_profile(path):
    return re.sub(r"([a-z]:[/\\]+Users[/\\]+)[^/\\]+", r"\g<1><USER>", path,
                  flags=re.IGNORECASE)


def archive_invocation(invocation):
    return {
        **invocation,
        "machine": {**invocation["machine"], "name": "<HOST>"},
        "command": [redact_profile(arg) for arg in invocation["command"]],
        "checked_files": [
            {**item, "path": redact_profile(item["path"])}
            for item in invocation["checked_files"]
        ],
    }


def latency(rows):
    parts = defaultdict(list)
    for row in rows:
        due, start, done = (int(row[key]) for key in
                            ("scheduled_ns", "api_start_ns", "completed_ns"))
        assert due <= start <= done
        for name, value in (("pre_api", start - due), ("api", done - start),
                            ("end_to_end", done - due)):
            parts[name].append(value)
    result = {}
    for name, values in parts.items():
        values.sort()
        result[name] = {f"p{p}_ms": values[(len(values) * p + 99) // 100 - 1] / 1e6
                        for p in (50, 95, 99)}
    return result


def backlog(records, duration):
    # Half-open intervals. Pending here means scheduled with no API start yet.
    ticks = defaultdict(int)
    for row in records:
        due, start = int(row["scheduled_ns"]), int(row["api_start_ns"])
        ticks[due] += 1
        ticks[start] -= 1
    times = sorted(set(ticks) | {0, 8_000_000_000, duration})
    depth = 0
    bins = []
    for label, low, high in (("first_hotspot", 0, 8_000_000_000),
                             ("second_hotspot", 8_000_000_000, duration),
                             ("after_window", duration, times[-1])):
        bins.append({"phase": label, "begin_s": low / 1e9, "end_s": high / 1e9,
                     "peak_waiting_to_start": 0, "peak_at_s": None,
                     "first_at_least_two_s": None, "last_at_least_two_end_s": None,
                     "total_at_least_two_s": 0.0})
    for now, end in zip(times, times[1:]):
        depth += ticks[now]
        phase = bins[0 if now < 8_000_000_000 else 1 if now < duration else 2]
        if depth > phase["peak_waiting_to_start"]:
            phase["peak_waiting_to_start"] = depth
            phase["peak_at_s"] = now / 1e9
        if depth >= 2:
            if phase["first_at_least_two_s"] is None:
                phase["first_at_least_two_s"] = now / 1e9
            phase["last_at_least_two_end_s"] = end / 1e9
            phase["total_at_least_two_s"] += (end - now) / 1e9
    return {"waiting_at_window_end": sum(int(r["scheduled_ns"]) <= duration < int(r["api_start_ns"])
                                         for r in records),
            "in_api_at_window_end": sum(int(r["api_start_ns"]) <= duration < int(r["completed_ns"])
                                       for r in records),
            "last_api_start_s": max(int(r["api_start_ns"]) for r in records) / 1e9,
            "last_completion_s": max(int(r["completed_ns"]) for r in records) / 1e9,
            "observation_intervals": bins}


def analyze(root, rate, baseline):
    run = root / "run"
    invocation = read(root / "invocation.json")
    execution = read(root / "execution.json")
    expected_command = baseline["command"].copy()
    expected_command[expected_command.index("--rate") + 1] = str(rate)
    command = invocation["command"].copy()
    assert Path(command[command.index("--run") + 1]).resolve() == run.resolve()
    command[command.index("--run") + 1] = expected_command[expected_command.index("--run") + 1]
    assert command == expected_command
    for field in ("revision", "machine", "python_version", "checked_files"):
        assert invocation[field] == baseline[field]
    assert execution["exit_code"] == 0
    config = read(run / "run-config.json")
    registration = read(run / "registration.json")
    assert registration["source"]["count"] == 4096 and not registration["formal"]
    assert registration["fixture_override"] and registration["actual_online_commit_bytes"] == 48 * 2**20
    assert registration["actual_recovery_commit_bytes"] == 48 * 2**20
    assert digest(run / "trace.jsonl") == config["trace"]["sha256"]
    for key, checksum in config["dataset"]["sha256"].items():
        assert digest(run / config["dataset"][key]) == checksum

    counters = read(run / "counters.json")
    evaluation = read(run / "evaluation.json")
    competition = read(run / "competition.json")
    recovery = read(run / "recover.log")
    assert not counters["run_incomplete"] and not counters["requires_review"]
    assert evaluation["verdict"] == "pass" and all(v == "pass" for v in evaluation["checks"].values())
    assert not competition["gate_failures"] and not competition["threshold_failures"]
    assert not competition["recovery_error"] and competition["recovery"] == recovery
    duration = int(counters["duration_ns"])
    assert duration == 16_000_000_000
    assert read(run / "build-report.json")["published"]
    assert int(read(run / "build-report.json")["node_count"]) == 4096

    queries = rows(run / "queries.jsonl")
    writes = rows(run / "writes.jsonl")
    receipts = rows(run / "receipts.jsonl")
    truth = rows(run / "ground-truth.jsonl")
    scores = evaluation["recall_at_k"]["per_query"]
    assert len(queries) == len(scores) == len(truth) == rate * 16 * 8 // 10
    assert {r["operation_id"] for r in queries} == {r["operation_id"] for r in truth} == {
        r["operation_id"] for r in scores}
    assert all(r["method"] == "exact_scan_float64" for r in truth)
    assert evaluation["recall_at_k"]["mean"] == competition["recall_at_10"] >= 0.85
    assert receipts == writes and len(receipts) == competition["confirmed_writes"] == rate * 16 // 5
    assert not evaluation["writes"]["uncertain"]
    end = int(counters["measurement_end_sequence"])
    assert int(counters["measurement_start_sequence"]) == 0
    ordered = sorted(receipts, key=lambda r: int(r["sequence"]))
    assert [int(r["sequence"]) for r in ordered] == list(range(1, end + 1))
    base = {value for (value,) in struct.iter_unpack("<Q", (run / "inputs/base.ids.u64").read_bytes())}
    stride = 384 * 4
    updates = run / config["dataset"]["updates"]
    update_bytes = updates.stat().st_size
    update_sha = digest(updates)
    latest = {}
    for row in ordered:
        assert (int(row["id"]) in base) == (row["operation"] == "upsert")
        offset = int(row["payload"]["row"]) * stride
        assert row["payload"]["file"] == config["dataset"]["updates"]
        assert 0 <= offset <= update_bytes - stride and row["payload"]["sha256"] == update_sha
        latest[row["id"]] = (row["sequence"], row["payload"]["row"])
    ledger = rows(run / "latest-receipts.jsonl")
    assert int(ledger[0]["latest_sequence"]) == end == int(recovery["latest_sequence"]) == len(receipts)
    assert latest == {r["id"]: (r["sequence"], r["payload_row"]) for r in ledger[1:]}
    assert len(latest) == int(recovery["checked_latest_ids"]) and int(recovery["continued_sequence"]) == end + 1

    counts = {}
    for kind, records, planned in (
        ("query", queries, rate * 16 * 8 // 10),
        ("insert", [r for r in writes if r["operation"] == "insert"], rate * 16 // 10),
        ("upsert", [r for r in writes if r["operation"] == "upsert"], rate * 16 // 10),
    ):
        by_type = counters["by_type"][kind]
        inside = sum(int(r["completed_ns"]) < duration for r in records)
        assert Counter(r["status"] for r in records) == {"ok": planned}
        assert int(by_type["scheduled"]) == int(by_type["succeeded"]) == len(records) == planned
        assert int(by_type["window_completed"]) == int(by_type["window_succeeded"]) == inside
        assert int(counters["pending_at_cutoff"][kind]) == 0
        counts[kind] = {"completed": len(records), "inside": inside, "outside": len(records) - inside}
    jobs = {}
    for phase in ("diskann", "convert", "online", "recover"):
        job = read(run / f"{phase}-job.json")
        limit = (48 if phase in ("online", "recover") else 1024) * 2**20
        assert job["exit_code"] == 0 and not job["timed_out"]
        assert job["limit_commit_bytes"] == limit and 0 < job["kernel_peak_job_commit_bytes"] <= limit
        jobs[phase] = job

    samples = rows(run / "samples.jsonl")
    trace = rows(run / "trace.jsonl")
    query_ids = struct.unpack("<128Q", (run / "inputs/query.ids.u64").read_bytes()[:128 * 8])
    heldout = set(query_ids)
    assert len(heldout) == 128
    last_sample = int(samples[-1]["sampled_ns"])
    result = {
        "rate": rate, "invocation": archive_invocation(invocation), "execution": execution,
        "recall_at_10": competition["recall_at_10"],
        "evaluated_snapshots": evaluation["snapshots"]["distinct"],
        "evaluation_checks": evaluation["checks"],
        "counts": counts, "recovery": recovery, "jobs": jobs,
        "drain_ms": int(counters["drain_ns"]) / 1e6,
        "window_query_qps": counts["query"]["inside"] / (duration / 1e9),
        "latency": {"query": latency(queries), "writes": latency(writes)},
        "scheduled_query_backlog": backlog(queries, duration),
        "engine_samples": {"sample_count": len(samples), "first_s": int(samples[0]["sampled_ns"]) / 1e9,
                           "last_s": last_sample / 1e9,
                           "peak_pending_writes": max(int(r["engine"]["pending_write_count"]) for r in samples),
                           "peak_merge_backlog_bytes": max(int(r["engine"]["merge_backlog_bytes"]) for r in samples)},
        "maintenance": competition["performance"]["maintenance"],
        "completed_merges": competition["merge_count"],
        "trace_coverage": {"heldout_query_ids": len({int(r["query_id"]) for r in queries} & heldout),
                           "revisit_query_ids": len({int(r["query_id"]) for r in queries} - heldout),
                           "write_payload_rows": len({r["payload_row"] for r in trace if r["kind"] == "write"})},
        "sha256": {name: digest(run / name) for name in
                   ("trace.jsonl", "queries.jsonl", "writes.jsonl", "receipts.jsonl", "latest-receipts.jsonl",
                    "ground-truth.jsonl", "evaluation.json", "samples.jsonl", "vamana_disk.index")},
    }
    return result


def main():
    batch, evidence = (Path(value) for value in sys.argv[1:])
    original = batch / "wildchat4096-48mib-local-001"
    comparison = batch / "rate-comparison-20261208"
    archived = read(comparison / "baseline-hashes-before.json")
    assert {str(p.relative_to(original)) for p in original.rglob("*") if p.is_file()} == {
        row["file"] for row in archived}
    assert all(digest(original / row["file"]) == row["sha256"] for row in archived)
    baseline = read(original / "invocation.json")
    result = [analyze(original if rate == 40 else comparison / f"{rate}-ops", rate, baseline)
              for rate in (10, 20, 30, 40)]
    assert len({r["sha256"]["trace.jsonl"] for r in result}) == 4
    (evidence / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                                          encoding="utf-8")


if __name__ == "__main__":
    main()
