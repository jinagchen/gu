"""Offline cross-check of EVAL results, request clocks, maintenance and recovery."""

import argparse
from collections import Counter, defaultdict
import csv
import json
import math
from pathlib import Path
from statistics import mean

from initial_graph import read, digest, require
from performance_diagnostics import collect, percentiles, jsonl_prefix
from phase1_capacity import fingerprint, MIB

SECOND = 10**9
MINUTE = 60 * SECOND
PHASES = "admission lock base incremental refine delta versions append sync publish background".split()
FIELDS = "ns hits shared issued bytes dispatch_ns".split()
EVENT = ("start end seq checkpoint pending retired reclaimed input output requested granted "
         "stage workspace available").split()


def dump(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)


def table(path, rows):
    with path.open("x", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=dict.fromkeys(k for row in rows for k in row))
        writer.writeheader()
        writer.writerows(rows)


def union(rows):
    spans = []
    for a, b in sorted((int(r["api_start_ns"]), int(r["completed_ns"])) for r in rows):
        if spans and spans[-1][1] >= a:
            spans[-1][1] = max(spans[-1][1], b)
        else:
            spans.append([a, b])
    return spans


def overlap(queries, writes):
    spans = union(writes)
    count = total = i = 0
    for q in sorted(queries, key=lambda r: int(r["api_start_ns"])):
        while i < len(spans) and spans[i][1] <= int(q["api_start_ns"]):
            i += 1
        count += i < len(spans) and spans[i][0] < int(q["completed_ns"])
    i = 0
    for a, b in union(queries):
        while i < len(spans) and spans[i][1] <= a:
            i += 1
        j = i
        while j < len(spans) and spans[j][0] < b:
            total += min(b, spans[j][1]) - max(a, spans[j][0])
            j += 1
    return count, total


def observations(run, trace):
    events, calls = [], {}
    names = [f"{p}_{key}" for p in PHASES for key in FIELDS]
    for path in run.glob("observation-*.csv"):
        with path.open(newline="") as stream:
            for kind, ordinal, reason, *row in csv.reader(stream):
                item = dict(zip(EVENT, map(int, row[:len(EVENT)]), strict=True))
                item.update(kind=kind, reason=reason, segments=row[len(EVENT)])
                if row[len(EVENT)+1:]:
                    item.update(zip(names, map(int, row[len(EVENT)+1:]), strict=True))
                if kind == "api":
                    key = trace[int(ordinal)]["operation_id"]
                    require(key not in calls, "duplicate observation")
                    calls[key] = item
                else:
                    events.append(item)
    return sorted(events, key=lambda r: r["start"]), calls


def check_ledger(acks, receipts, ledger, recovery, end):
    require(acks == receipts, "receipt mismatch")
    latest = {}
    for seq, row in enumerate(sorted(acks, key=lambda r: int(r["sequence"])), 1):
        require(int(row["sequence"]) == seq, "broken sequence")
        latest[int(row["id"])] = dict(id=row["id"], sequence=row["sequence"],
                                     payload_row=row["payload"]["row"])
    require(len(acks) == end and ledger == [{"latest_sequence": str(end)}] +
            [latest[key] for key in sorted(latest)], "wrong recovery ledger")
    require(recovery and int(recovery["checked_latest_ids"]) == len(latest)
            and int(recovery["latest_sequence"]) == end and
            int(recovery["continued_sequence"]) == end + 1, "recovery mismatch")
    return len(latest)


def terminals(trace, reads, writes, counters):
    plan = {r["operation_id"]: r for r in trace}
    seen, observed = set(), defaultdict(Counter)
    duration = int(counters["duration_ns"])
    for r in reads + writes:
        key = r["operation_id"]
        require(key in plan and key not in seen, "unknown or repeated terminal")
        seen.add(key)
        t = plan[key]
        kind = r.get("operation", "query")
        require(kind == t.get("operation", t["kind"]) and r["run_id"] == t["run_id"],
                "operation mismatch")
        if kind == "query":
            require(r["query_id"] == t["query_id"], "wrong query")
        else:
            require(r["id"] == t["id"] and r["payload"]["row"] == t["payload_row"],
                    "wrong write payload")
        counts = observed[kind]
        counts[{"ok": "succeeded", "error": "failed", "rejected": "rejected"}[r["status"]]] += 1
        if int(r["completed_ns"]) < duration:
            counts["window_completed"] += 1
            counts["window_succeeded"] += r["status"] == "ok"
    planned = Counter(r.get("operation", r["kind"]) for r in trace)
    require(len(plan) == len(trace), "duplicate plan")
    for kind, n in planned.items():
        actual = observed[kind]
        actual["scheduled"] = n
        actual["pending"] = n - sum(actual[k] for k in ("succeeded", "failed", "rejected"))
        require(all(int(counters["by_type"][kind][k]) == actual[k] for k in
                    ("succeeded", "failed", "rejected", "window_completed", "window_succeeded",
                     "pending", "scheduled")), "terminal counters disagree")
    return sorted(plan.keys() - seen)


def latency(row):
    return int(row["completed_ns"]) - int(row["scheduled_ns"])


def attribute(rows, calls):
    if not rows or not calls:
        return {}
    slow = sorted(rows, key=latency, reverse=True)[:math.ceil(len(rows) / 100)]
    result = {}
    for name, cohort in (("all", rows), ("slow", slow)):
        sampled = [r for r in cohort if r["operation_id"] in calls]
        items = [calls[r["operation_id"]] for r in sampled]
        if items:
            result[name] = {key: mean(r[key] for r in items) for key in items[0]
                            if key == "workspace" or key.startswith(tuple(p + "_" for p in PHASES))}
            result[name].update(n=len(items), population=len(cohort),
                                e2e_ns=mean(map(latency, sampled)),
                                queue_ns=mean(int(r["api_start_ns"]) - int(r["scheduled_ns"])
                                              for r in sampled))
    return result


def windows(reads, writes, samples, calls, duration):
    """Half-open intervals; latency follows arrivals, throughput follows completions."""
    minutes, groups = [], {}
    sizes = [MINUTE, duration]
    if duration >= 30 * MINUTE:
        sizes.append(10 * MINUTE)
    for size in sizes:
        for a in range(0, duration, size):
            b = min(a + size, duration)
            record = dict(start_s=a / SECOND, end_s=b / SECOND)
            group = {}
            for name, rows in (("query", reads), ("write", writes)):
                planned = [r for r in rows if a <= int(r["scheduled_ns"]) < b]
                success = [r for r in planned if r["status"] == "ok"]
                done = [r for r in rows if a <= int(r["completed_ns"]) < b]
                record[name + "_terminal_by_arrival"] = len(planned)
                record[name + "_ok_by_arrival"] = len(success)
                record[name + "_completed"] = len(done)
                record[name + "_window_ok"] = sum(r["status"] == "ok" for r in done)
                record[name + "_cumulative_ok"] = sum(r["status"] == "ok" and
                    int(r["completed_ns"]) < b for r in rows)
                for part, left, right in (("e2e", "scheduled_ns", "completed_ns"),
                                          ("queue", "scheduled_ns", "api_start_ns"),
                                          ("api", "api_start_ns", "completed_ns")):
                    values = [int(r[right]) - int(r[left]) for r in success]
                    for key, value in percentiles(values).items():
                        record[f"{name}_{part}_{key}"] = value
                group[name] = attribute(success, calls)
            records = [s for s in samples if a <= int(s["sampled_ns"]) < b and "engine" in s]
            record["samples"] = len(records)
            times = [a] + [int(s["sampled_ns"]) for s in records] + [b]
            record["max_gap_ms"] = max(y - x for x, y in zip(times, times[1:])) / 1e6
            if records:
                last = records[-1]["engine"]
                for key in ("active_disk_segments", "checkpoint_sequence", "maintenance_failures",
                            "compactions_completed", "segments_pending_reclamation",
                            "merge_candidate_graph_bytes", "pending_reclamation_graph_bytes"):
                    record[key] = int(last[key])
                for key in ("merge_backlog_bytes", "pending_write_count"):
                    record["peak_" + key] = max(int(s["engine"][key]) for s in records)
            if size == MINUTE:
                minutes.append(record)
            groups[f"{a // SECOND}-{b // SECOND}"] = dict(metrics=record, attribution=group)
    return minutes, groups


def job(run, name):
    report = read(run / f"{name}-job.json")
    peak = report["kernel_peak_job_commit_bytes"]
    require(report["limit_commit_bytes"] == 73 * MIB and 0 < peak <= 73 * MIB
            and report["exit_code"] == 0 and report["timed_out"] is False, f"bad {name} Job")
    return peak


def verdict(conditions):
    return "pass" if all(conditions) else "fail"


def gates(s):
    correct = verdict([s["recall"] >= .85, s["score"] == "pass", s["latest_ids"] > 0,
                       s["uncertain"] == 0, s["overlap_ns"] > 0, not s["missing"],
                       s["insert_ok"] > 0, s["upsert_ok"] > 0, not s["review"]])
    team = verdict([s["qps"] >= 18.24, s["read99"] <= 750, s["write99"] <= 400,
                    s["wa"] <= 128, s["rejected_fraction"] <= .01, s["pending"] <= 16,
                    s["drain_ms"] <= 2000, s["backlog"] <= 71680])
    clean = (correct == team == "pass" and not s["failures"] and not s["maintenance_errors"]
             and not s["dropped"] and not s["io_errors"] and not s["incomplete"])
    long = verdict([clean, s["queries"] == 34560, s["acks"] == 8640, s["window_acks"] >= 8554,
                    s["merges"] >= 3, s["latest_ids"] == 8630, not s["negative_control"],
                    s["formal"]]) if s["seconds"] == 1800 else "n/a"
    sprint = verdict([s["recall"] >= .95, s["read99"] <= 150, s["write99"] <= 100, s["wa"] <= 64])
    return dict(correct=correct, team=team, long=long, sprint=sprint, clean=clean)


def audit(run, out):
    incomplete = []
    trace, reads, writes, samples, receipts, ledger = [
        list(jsonl_prefix(run / (name + ".jsonl"), incomplete))
        for name in ("trace", "queries", "writes", "samples", "receipts", "latest-receipts")]
    cfg = read(run / "run-config.json")
    duration = int(cfg["measurement"]["duration_ms"]) * 10**6
    ok = [r for r in reads if r["status"] == "ok"]
    acks = [r for r in writes if r["status"] == "ok"]
    diag = collect(run)
    dump(out / "diagnostics.json", diag)
    events, calls = observations(run, trace)
    table(out / "maintenance.csv", events)
    minutes, groups = windows(reads, writes, samples, calls, duration)
    for entry in diag["minutes"]:
        i = entry["minute"]
        if i < len(minutes):
            for k, v in entry.get("engine_counter_increase", {}).items():
                minutes[i]["diff_" + k] = v
    table(out / "minutes.csv", [r for r in minutes if r["samples"] or
          r["query_terminal_by_arrival"] or r["write_terminal_by_arrival"]])
    dump(out / "windows.json", groups)
    problems = sorted([r for r in reads + writes if r["status"] != "ok"],
                      key=lambda r: int(r["completed_ns"]))
    first = {}
    for event in events:
        if event["reason"] != "ok":
            first.setdefault(event["reason"], event)
    for row in problems:
        t = int(row["completed_ns"])
        name = row.get("operation", "query") + "_" + row["error"]["code"]
        if name not in first:
            prior = next((e for e in reversed(events) if e["end"] <= t), {})
            first[name] = dict(prior, operation_id=row["operation_id"], completed=t,
                               error=row["error"]["message"])
    table(out / "first.csv", [dict(issue=k, **v) for k, v in first.items()])
    dump(out / "issues.json", dict(first=first, incomplete=incomplete, failures=problems))
    require(not incomplete, f"missing or truncated: {incomplete}")
    effective = read(run / "effective-config.json")
    effective.pop("unbudgeted_metadata_bytes")
    require(effective == cfg and digest(run / "trace.jsonl") == cfg["trace"]["sha256"],
            "effective configuration or trace mismatch")
    cap = read(run / "capacity.json")
    seed = read(run / "seed-copy.json")
    require(cap["trace"] == fingerprint(run)[0] and seed["build_id"] == cfg["index"]["build_id"]
            and seed["sha256"] == read(run / "seed-after.json")["verified_sha256"], "identity")
    c = read(run / "counters.json")
    summary = read(run / "summary.json")
    m = summary["maintenance"]
    end = int(c["measurement_end_sequence"])
    missing = terminals(trace, reads, writes, c)
    recovery = read(run / "recover.log")
    distinct = check_ledger(acks, receipts, ledger, recovery, end)
    overlap_count, overlap_ns = overlap(ok, acks)
    score = read(run / "evaluation.json")
    obs = read(run / "observation.json")
    io = c["engine_counters"]
    parts = {k: int(io[k]) for k in ("wal_bytes_written", "checkpoint_bytes_written",
                                     "merge_bytes_written")}
    metrics = groups[f"0-{duration // SECOND}"]["metrics"]
    require(int(c["duration_ns"]) == duration and int(c["measurement_start_sequence"]) == 0
            and int(m["published_sequence"]) == end and score["writes"]["acknowledged"] == end
            and score["queries"]["ok"] == len(ok) and score["run_id"] == cfg["run_id"],
            "end sequence, duration or score mismatch")
    samples = [s["engine"] for s in samples if "engine" in s]
    require(samples and all(int(samples[-1][key]) <= value for key, value in parts.items()),
            "missing samples or counters regressed")
    dump(out / "tail.json", dict(final=m, last_sample=samples[-1],
         after_last_sample={k: v - int(samples[-1][k]) for k, v in parts.items()},
         resources=summary["resources"], read_path=summary["read_path"], observation=obs))
    expected_calls = {r["operation_id"] for r in reads + writes if r["api_start_ns"] is not None}
    lost = len(expected_calls ^ calls.keys()) if obs["detail"] else len(calls)
    reg = read(run / "registration.json")
    require(not reg["fixture_override"] and reg["actual_online_commit_bytes"] ==
            reg["actual_recovery_commit_bytes"] == 73 * MIB, "invalid registration")
    counts = Counter(r["operation"] for r in acks)
    result = dict(run=cfg["run_id"], seed=seed["sha256"], body=cap["trace"]["body"],
                  seconds=duration / SECOND, background=cap["background_mib"], detail=obs["detail"],
                  formal=reg["formal"], negative_control=cap["negative_control"], score=score["verdict"],
                  recall=score["recall_at_k"]["mean"], queries=len(ok), acks=len(acks),
                  insert_ok=counts["insert"], upsert_ok=counts["upsert"], latest_ids=distinct,
                  continued=int(recovery["continued_sequence"]), window_acks=metrics["write_window_ok"],
                  window_queries=metrics["query_window_ok"], drain_acks=end - metrics["write_window_ok"],
                  drain_queries=len(ok) - metrics["query_window_ok"], missing=len(missing),
                  rejected_fraction=sum(r["status"] == "rejected" for r in problems) / len(trace),
                  timeouts=sum(r["error"]["code"] == "deadline_exceeded" for r in problems),
                  failures=len(problems), pending=metrics["peak_pending_write_count"],
                  dropped=obs["dropped"] + lost, review=c["requires_review"],
                  uncertain=sum((r["error"] or {}).get("write_effect") == "may_have_applied"
                                for r in writes), incomplete=c["run_incomplete"],
                  qps=metrics["query_window_ok"] * SECOND / duration,
                  read99=metrics["query_e2e_p99_ms"], write99=metrics["write_e2e_p99_ms"],
                  backlog=metrics["peak_merge_backlog_bytes"], drain_ms=int(c["drain_ns"]) / 1e6,
                  wa=sum(parts.values()) / (end * cfg["dataset"]["dimension"] * 4), **parts,
                  overlap_queries=overlap_count, overlap_ns=overlap_ns,
                  online_peak=job(run, "online"), recovery_peak=job(run, "recover"),
                  merges=int(summary["compactions_completed"]), io_errors=int(io["io_read_errors"]),
                  maintenance_errors=int(m["maintenance_failures"]), checkpoint=int(m["checkpoint_sequence"]),
                  final_backlog=int(m["merge_backlog_bytes"]), retired=int(m["segments_pending_reclamation"]))
    require(result["pending"] == int(summary["sampled_peak_pending_writes"])
            and result["backlog"] == int(summary["sampled_peak_merge_backlog_bytes"])
            and result["qps"] == summary["window_completed_qps"], "summary disagrees with raw logs")
    return {**result, **gates(result)}


def run_audit(run, out):
    out.mkdir(parents=True, exist_ok=False)
    try:
        result = audit(run, out)
    except (OSError, ValueError, KeyError, IndexError, TypeError, ArithmeticError) as error:
        result = dict(run=run.name, error=str(error), clean=False,
                      **dict.fromkeys(("correct", "team", "long", "sprint"), "unknown"))
    dump(out / "summary.json", result)
    table(out / "summary.csv", [result])
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    report = run_audit(options.run, options.output)
    print(json.dumps(report))
    raise SystemExit(int(not report["clean"] or report["long"] == "fail"))
