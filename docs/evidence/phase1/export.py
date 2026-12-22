"""Export small, reproducible tables from immutable phase-one run directories."""
import argparse
import csv
from collections import defaultdict
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/benchmark"))
from phase1_audit import attribute, digest, dump, observations, read, require, table
from inspect_run import read_lines


def rows(path):
    with path.open(newline="", encoding="utf-8-sig") as stream:
        return list(csv.DictReader(stream))


def boundaries(run, out, max_backlog):
    """Pair anomalies with Stats samples by their estimated end times."""
    samples = []
    markers = {}
    for sample in read_lines(run / "samples.jsonl"):
        if "engine" not in sample:
            continue
        stats = sample["engine"]
        start = int(sample["sampled_ns"])
        t = start + int(stats["stats_collection_ns"])
        samples.append((t, start, stats))
        if int(stats["merge_backlog_bytes"]) > max_backlog:
            markers.setdefault("tail_over_limit", (t, "", "sample"))
        if int(stats["maintenance_failures"]):
            markers.setdefault("maintenance_error_counter", (t, "", "sample"))
    for issue in rows(out / "first.csv"):
        key = issue["issue"]
        if issue.get("completed"):
            markers[key] = int(issue["completed"]), issue["operation_id"], issue["error"]
        else:
            markers[key] = int(issue["start"]), "", issue["kind"]
    acks = []
    for r in read_lines(run / "writes.jsonl"):
        when = int(r["completed_ns"])
        if r["status"] == "ok":
            acks.append((when, int(r["sequence"])))
        elif r["api_start_ns"] is not None:
            # Client queue rejections and a full Delta both use resource_exhausted.
            key = f"api_{r['operation']}_{r['error']['code']}"
            if key not in markers or markers[key][0] > when:
                markers[key] = when, r["operation_id"], r["error"]["message"]
    if acks:
        last = max(acks)
        markers["last_ack"] = last[0], "", f"sequence {last[1]}"
    for key, (t, op, message) in sorted(markers.items(), key=lambda item: item[1][0]):
        before = [seq for when, seq in acks if when <= t]
        row = dict(issue=key, t_s=t/1e9, operation=op, reason=message,
                   acks_completed=len(before), highest_completed_seq=max(before, default=0))
        near = next(((end, start, s) for end, start, s in reversed(samples) if end <= t), None)
        if near:
            end, start, s = near
            row.update(stats_start_s=start/1e9, estimated_stats_end_s=end/1e9)
            for field in ("checkpoint_sequence", "merge_backlog_bytes", "active_disk_segments",
                          "segments_pending_reclamation", "compactions_completed",
                          "maintenance_failures", "last_merge_input_rows"):
                row[field] = s[field]
        yield row


def worker_demand(run, config):
    """Measure worker time, not CPU. Offered load assumes observed service cost."""
    workload = config["workload"]
    totals = defaultdict(lambda: defaultdict(int))
    for kind in ("queries", "writes"):
        for row in read_lines(run / (kind + ".jsonl")):
            if row["status"] != "ok":
                continue
            start, finish = int(row["api_start_ns"]), int(row["completed_ns"])
            for size in (60, 600, 1800):
                a = int(row["scheduled_ns"]) // (size * 10**9) * size
                t = totals[a, size]
                t[kind] += 1
                t[kind + "_ns"] += finish - start
                t[kind + "_wait"] += start - int(row["scheduled_ns"])
                # Charge only the intersection with the wall clock bucket.
                for j in range(start // (size * 10**9), (finish - 1) // (size * 10**9) + 1):
                    left = j * size
                    totals[left, size]["occupied"] += (
                        min(finish, (left + size) * 10**9) - max(start, left * 10**9))
    for (a, size), t in sorted(totals.items()):
        if a >= 1800:
            continue
        record = dict(start_s=a, end_s=a+size, seconds=size,
                      successful_api_workers=t["occupied"] / size / 1e9)
        for kind in ("queries", "writes"):
            n = t[kind]
            record[kind] = n
            if n:
                record[kind + "_api_ms"] = t[kind + "_ns"] / n / 1e6
                record[kind + "_queue_ms"] = t[kind + "_wait"] / n / 1e6
        if t["queries"] and t["writes"]:
            q = workload["query_fraction"]
            record["projected_workers"] = workload["target_ops_per_second"] * (
                q * record["queries_api_ms"] + (1-q) * record["writes_api_ms"]) / 1000
        yield record


def views(run, out, config):
    """Replay only the sizes actually published. Check each transition against the next event."""
    trace = list(read_lines(run / "trace.jsonl"))
    _, calls = observations(run, trace)
    sizes = []
    states = {1: []}
    for ev in rows(out / "maintenance.csv"):
        if not ev["segments"]:
            continue
        before = list(map(int, ev["segments"].split(":")))
        require(before[0] == int(config["dataset"]["vector_count"]) and
                sorted(before[1:]) == sizes, "wrong reconstructed segment list")
        output = int(ev["output"])
        if ev["reason"] != "ok" or not output:
            continue
        if ev["kind"] == "merge":
            require(sum(sizes[:2]) == int(ev["input"]), "merge selection differs")
            sizes = sizes[2:]
        sizes = sorted([*sizes, output])
        states[len(states)+1] = sizes
    require(len(states) == int(read(run / "summary.json")["maintenance"]["view_generation"]),
            "missing publication")
    grouped = defaultdict(list)
    for q in read_lines(run / "queries.jsonl"):
        if q["status"] == "ok":
            grouped[int(q["view_generation"])].append(q)
    for generation, queries in sorted(grouped.items()):
        sizes = states[generation]
        stats = attribute(queries, calls)["all"]
        require(stats["n"] == len(queries), "incomplete detailed observations")
        yield dict(generation=generation, segments=len(sizes), disk_delta_rows=sum(sizes),
                   individual_rows=":".join(map(str, sizes)), **stats)


def online_only(run, windows, detail, verdict):
    """Keep real online metrics if the negative control cannot continue after restart."""
    c = read(run / "counters.json")
    s = read(run / "summary.json")
    m = s["maintenance"]
    cfg = read(run / "effective-config.json")
    duration = int(cfg["measurement"]["duration_ms"]) // 1000
    w = windows[f"0-{duration}"]["metrics"]
    counts = c["by_type"]
    acks = detail["acks"]
    parts = {k: int(c["engine_counters"][k]) for k in (
        "wal_bytes_written", "checkpoint_bytes_written", "merge_bytes_written")}
    planned = sum(int(t["scheduled"]) for t in counts.values())
    require(read(run / "capacity.json")["negative_control"] and planned == 43200,
            "only for the negative control")
    obs = read(run / "observation.json")
    return dict(run=c["run_id"], seed=read(run / "seed-copy.json")["sha256"],
                body=read(run / "capacity.json")["trace"]["body"], seconds=duration,
                background=read(run / "capacity.json")["background_mib"], detail=obs["detail"],
                formal=read(run / "registration.json")["formal"], negative_control=True,
                dropped=obs["dropped"], io_errors=int(c["engine_counters"]["io_read_errors"]),
                incomplete=c["run_incomplete"], review=c["requires_review"],
                insert_ok=int(counts["insert"]["succeeded"]), upsert_ok=int(counts["upsert"]["succeeded"]),
                retired=int(m["segments_pending_reclamation"]),
                timeouts=sum((row["error"] or {}).get("code") == "deadline_exceeded"
                             for name in ("queries", "writes")
                             for row in read_lines(run / (name + ".jsonl"))),
                acks=acks, queries=detail["queries"], ledger_ids=detail["latest_ledger_ids"],
                continued=None, recovery_error=read(run / "competition.json")["recovery_error"],
                score=verdict["verdict"], recall=verdict["recall_at_k"]["mean"],
                window_acks=w["write_window_ok"], window_queries=w["query_window_ok"],
                drain_acks=acks-w["write_window_ok"], drain_queries=detail["queries"]-w["query_window_ok"],
                missing=len(detail["missing"]), uncertain=detail["uncertain"],
                rejected_fraction=sum(int(t["rejected"]) for t in counts.values()) / planned,
                failures=planned-detail["queries"]-acks-len(detail["missing"]),
                qps=w["query_window_ok"]/duration, read99=w["query_e2e_p99_ms"],
                write99=w["write_e2e_p99_ms"], pending=w["peak_pending_write_count"],
                backlog=w["peak_merge_backlog_bytes"], drain_ms=int(c["drain_ns"])/1e6,
                wa=sum(parts.values())/(acks*cfg["dataset"]["dimension"]*4), **parts,
                checkpoint=m["checkpoint_sequence"], final_backlog=m["merge_backlog_bytes"],
                merges=s["compactions_completed"], maintenance_errors=m["maintenance_failures"],
                online_peak=read(run / "online-job.json")["kernel_peak_job_commit_bytes"],
                recovery_peak=read(run / "recover-job.json")["kernel_peak_job_commit_bytes"],
                overlap_queries=detail["overlap_queries"], overlap_ns=detail["overlap_ns"])


def collect(batch, dest):
    dest.mkdir(parents=True, exist_ok=False)
    reg = read(batch / "registration.json")
    identity = digest(batch / "registration.json")
    require(identity == read(batch / "registration.sha256.json")["sha256"], "bad registration")
    results, minutes, periods, first, commands, evidence, profiles = [], [], [], [], [], [], []
    workers, timeline, by_view = [], [], []
    for name in ("seed", "integration01-events", "integration01-detail", *reg["commands"]):
        start = batch / f"meta/{name}.start.json"
        if not start.exists():
            continue
        launch = read(start)
        end = read(batch / f"meta/{name}.exit.json")
        commands.append(dict(case=name, started=launch["at"], ended=end["at"],
                             exit=end["code"], command=launch["command"]))
        if name not in reg["commands"]:
            continue
        require(launch["argv"] == reg["commands"][name], "unregistered command")
        run, out = batch / "runs" / name, batch / "evidence" / name
        extra = batch / "supplement" / name
        summary = read(out / "summary.json")
        detail = read(extra / "supplement.json")
        verdict = read(run / "evaluation.json")
        raw = read(out / "hashes.json")
        for path in ("effective-config.json", "seed-copy.json", "seed-after.json",
                     "trace.jsonl", "counters.json", "summary.json", "online-job.json",
                     "queries.jsonl", "writes.jsonl", "receipts.jsonl", "latest-receipts.jsonl",
                     "evaluation.json", "recover-job.json", "recover.log", "capacity.json"):
            require(digest(run / path) == raw[path], f"{name}: changed {path}")
        for path in (out / "hashes.json", out / "summary.json", out / "windows.json",
                     out / "minutes.csv", out / "issues.json", out / "maintenance.csv",
                     extra / "supplement.json", start):
            evidence.append(dict(case=name, path=path.relative_to(batch).as_posix(),
                                 sha256=digest(path)))
        stamps = read(run / "seed-copy.json")
        config = read(run / "effective-config.json")
        seconds = int(config["measurement"]["duration_ms"]) // 1000
        if seconds == 1800:
            workers.extend(dict(case=name, **row) for row in worker_demand(run, config))
        timeline.extend(dict(case=name, **row) for row in
                        boundaries(run, out, reg["merge_backlog_bytes_max"]))
        expected = reg["preflight"]["long" if seconds == 1800 else "short"]
        require(stamps["sha256"] == digest(batch / "seed/seed.json")
                == read(run / "seed-after.json")["verified_sha256"] and
                read(run / "capacity.json")["trace"]["body"] == expected["body"] and
                raw["trace.jsonl"] == config["trace"]["sha256"], "identity mismatch")
        require(detail["acks"] == verdict["writes"]["acknowledged"]
                and detail["queries"] == verdict["queries"]["ok"], "score mismatch")
        windows = read(out / "windows.json")
        if name == "d8" and "error" in summary:
            summary.update(online_only(run, windows, detail, verdict))
        for key, record in windows.items():
            left, right = map(int, key.split("-"))
            if right - left in (600, seconds):
                periods.append(dict(case=name, **record["metrics"]))
        for item in rows(out / "minutes.csv"):
            minutes.append(dict(case=name, **item))
        for item in rows(out / "first.csv"):
            first.append(dict(case=name, **{k: v for k, v in item.items()
                                             if not k.endswith(("_ns", "_hits", "_bytes",
                                                               "_shared", "_issued"))}))
        if (extra / "profiles.csv").exists():
            profiles.extend(dict(case=name, **r) for r in rows(extra / "profiles.csv"))
            by_view.extend(dict(case=name, **r) for r in views(run, out, config))
        results.append(dict(case=name, **summary, trace_sha256=raw["trace.jsonl"],
                            recall_ok_only=verdict["recall_at_k"]["mean_ok_only"],
                            peak_success_api=max(map(int, detail["api_ns_by_concurrency"])),
                            full_workers_s=detail["api_ns_by_concurrency"].get("8", 0) / 1e9,
                            peak_inflight=detail["read_path"]["peak_inflight_reads"],
                            peak_workspace=detail["maintenance"]["workspace_peak_bytes"]))
    dump(dest / "results.json", dict(registration_sha256=identity, runs=results))
    for filename, records in (("results", results), ("commands", commands), ("minutes", minutes),
                              ("first", first), ("periods", periods), ("hashes", evidence),
                              ("profiles", profiles), ("workers", workers), ("timeline", timeline),
                              ("views", by_view)):
        if records:
            table(dest / f"{filename}.csv", records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    collect(args.batch, args.output)
