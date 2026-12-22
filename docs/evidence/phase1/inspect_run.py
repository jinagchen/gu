"""Read-only supplemental evidence. Independent of the registered decision gates."""
from collections import Counter
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/benchmark"))
from phase1_audit import attribute, dump, observations, overlap, read, require, table, terminals


def concurrency(rows):
    """Integrate half-open successful API intervals; ends precede starts on ties."""
    changes = Counter()
    for row in rows:
        start, end = int(row["api_start_ns"]), int(row["completed_ns"])
        require(int(row["scheduled_ns"]) <= start <= end, "nonmonotonic request clock")
        changes[start] += 1
        changes[end] -= 1
    busy = Counter()
    previous = current = 0
    for when, delta in sorted(changes.items()):
        busy[current] += when - previous
        current += delta
        previous = when
    require(current == 0 and min(busy) >= 0, "invalid intervals")
    return {k: v for k, v in busy.items() if k and v}


def cohort(rows, calls, seconds):
    spans = [(0, seconds)]
    if seconds == 240:
        spans.extend([(0, 20), (20, 30), (30, 40), (40, 50), (50, 60), (60, 120), (120, 240)])
    elif seconds == 1800:
        spans.extend([(0, 600), (600, 1200), (1200, 1800)])
    for a, b in spans:
        group = [r for r in rows if a * 10**9 <= int(r["scheduled_ns"]) < b * 10**9]
        for name, stats in attribute(group, calls).items():
            yield dict(start=a, end=b, cohort=name, **stats)


def read_lines(path):
    with path.open("rb") as f:
        for line in f:
            yield json.loads(line)


def verify_writes(run, writes, end):
    """Validate the recovery *input*, not the outcome of the subsequent restart."""
    require(writes == list(read_lines(run / "receipts.jsonl")), "receipts disagree")
    latest = {}
    for i, row in enumerate(sorted(writes, key=lambda r: int(r["sequence"])), 1):
        require(int(row["sequence"]) == i, "non-contiguous receipts")
        latest[int(row["id"])] = dict(id=row["id"], sequence=row["sequence"],
                                      payload_row=row["payload"]["row"])
    expected = [{"latest_sequence": str(end)}, *(latest[k] for k in sorted(latest))]
    require(len(writes) == end and expected == list(read_lines(run / "latest-receipts.jsonl")),
            "invalid recovery input")
    return len(latest)


def inspect(run, output):
    trace, reads, writes = [
        list(read_lines(run / f"{key}.jsonl")) for key in ("trace", "queries", "writes")]
    counts = read(run / "counters.json")
    seconds = int(counts["duration_ns"]) // 10**9
    missing = terminals(trace, reads, writes, counts)
    config = read(run / "effective-config.json")
    rate = config["workload"]["target_ops_per_second"]
    planned = {r["operation_id"]: r["arrival_index"] * 10**9 // rate for r in trace}
    require(all(planned[r["operation_id"]] == int(r["scheduled_ns"]) for r in reads + writes),
            "wrong scheduled time")
    queries = [r for r in reads if r["status"] == "ok"]
    acks = [r for r in writes if r["status"] == "ok"]
    end = int(counts["measurement_end_sequence"])
    distinct = verify_writes(run, acks, end)
    events, calls = observations(run, trace)
    profiles = [dict(operation=kind, **row) for kind, rows in (("query", queries), ("write", acks))
                for row in cohort(rows, calls, seconds)]
    snapshot = read(run / "summary.json")
    iq, iw, both = (concurrency(rows) for rows in (queries, acks, queries + acks))
    common, duration = overlap(queries, acks)
    require(max(both) <= config["workload"]["workers"] and
            sum(iq.values()) + sum(iw.values()) - sum(both.values()) == duration,
            "overlap does not reconcile")
    reasons = Counter((r["kind"], r["reason"]) for r in events)
    issues = [r for r in reads + writes if r["status"] != "ok"]
    uncertain = sum((r["error"] or {}).get("write_effect") == "may_have_applied" for r in writes)
    by_error = Counter((r.get("operation", "query"), r["status"], r["error"]["message"])
                       for r in issues)
    stats = dict(run=counts["run_id"], missing=missing, uncertain=uncertain,
                 queries=len(queries), acks=len(acks), latest_ledger_ids=distinct,
                 read_api_ns_by_concurrency=iq, write_api_ns_by_concurrency=iw,
                 api_ns_by_concurrency=both, overlap_queries=common, overlap_ns=duration,
                 maintenance=snapshot["maintenance"], read_path=snapshot["read_path"],
                 counters=counts["engine_counters"], resources=snapshot["resources"],
                 outcomes={":".join(key): n for key, n in by_error.items()},
                 events={":".join(key): n for key, n in reasons.items()})
    output.mkdir(exist_ok=False, parents=True)
    if profiles:
        table(output / "profiles.csv", profiles)
    dump(output / "supplement.json", stats)
    print(run.name, "max workers", max(both), "overlap", common, "acks", end, "issues", len(issues))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    inspect(args.run, args.output)
