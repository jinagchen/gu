"""Prepare, run and score one independent RecallFlow competition experiment."""

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from evaluation import check, static_fixture as fx

MIB = 1 << 20
FILES = {"vectors": "base.f32", "ids": "base.ids.u64", "queries": "queries.f32",
         "query_ids": "query.ids.u64", "upserts": "update-pool.f32"}
SEED = 20261128


def synthetic(run, count, dimension, seed):
    rng = np.random.Generator(np.random.PCG64(seed))
    centers = rng.standard_normal((64, dimension)).astype("<f4")
    inputs = run / "inputs"
    base = centers[np.arange(count) % len(centers)] + rng.normal(0, .15, (count, dimension))
    base.astype("<f4").tofile(inputs / FILES["vectors"])
    (1001 + np.arange(count, dtype="<u8") * 7).tofile(inputs / FILES["ids"])
    queries = 96
    source = base[rng.integers(0, count, queries)]
    (source + rng.normal(0, .0125, source.shape)).astype("<f4").tofile(inputs / FILES["queries"])
    (5001 + np.arange(queries, dtype="<u8")).tofile(inputs / FILES["query_ids"])
    pool = centers[np.arange(256) % len(centers)] + rng.normal(0, .15, (256, dimension))
    pool.astype("<f4").tofile(inputs / FILES["upserts"])
    return {"group": "synthetic", "count": count, "dimension": dimension, "seed": seed,
            "nominal": False, "generator": "PCG64 clustered normal v1"}


def memory(total):
    regions = {"cache_bytes": 15, "delta_bytes": 10, "metadata_bytes": 10, "reserve_bytes": 10}
    result = {key: total * percentage // 100 for key, percentage in regions.items()}
    result["workspace_bytes"] = total - sum(result.values())
    return {key: str(value) for key, value in {"total_bytes": total, **result}.items()}


def setup(args):
    run = args.run
    run.mkdir(parents=True, exist_ok=False)
    inputs = run / "inputs"
    inputs.mkdir()
    if args.dataset:
        source = check.load(args.dataset / "dataset.json")
        for key, name in FILES.items():
            path = args.dataset / name
            check.require(check.digest(path) == source["sha256"][key], f"Dataset hash mismatch: {name}")
            shutil.copyfile(path, inputs / name)
    else:
        source = synthetic(run, args.synthetic_rows, args.dimension, args.seed)
    count, dimension = source["count"], source["dimension"]
    agent_workload = source["group"] in ("agent", "agent-wildchat")
    query_ids = np.fromfile(inputs / FILES["query_ids"], dtype="<u8")
    ids = np.memmap(inputs / FILES["ids"], dtype="<u8", mode="r")
    check.require(count > 10 and dimension in (128, 384) and len(ids) == count and
                  np.all(ids[1:] > ids[:-1]) and ids[0] > 0 and len(query_ids) > 0,
                  "Expected sorted positive base IDs, queries and 128D or 384D vectors")
    pool = np.memmap(inputs / FILES["upserts"], mode="r", dtype="<f4").reshape(-1, dimension)
    check.require(len(pool) > 0 and np.isfinite(pool).all(), "Invalid update pool")
    theoretical = count * dimension * 4 * args.percent // 100
    limit_mib = args.fixture_mib if args.fixture_mib is not None else theoretical // MIB
    check.require(1 <= limit_mib <= 65536,
                  "The registered limit is outside the Windows Job launcher's 1–65536 MiB range")
    if args.formal:
        static = args.read_percent == 100
        valid_timing = (args.warmup_ms >= 60_000 and args.duration_ms >= 300_000
                        if static else args.duration_ms >= 1_800_000)
        check.require(args.fixture_mib is None and args.dataset is not None and
                      source.get("nominal") and valid_timing and args.build_type == "Release",
                      "Formal Release runs need registered data, a real capacity ratio, and either "
                      "60 s warmup plus 300 s static measurement or 30 min mixed measurement")
        check.require(args.registration is not None, "Register performance thresholds before a formal run")
        if source["group"] == "sift1m":
            check.require(source.get("source_archive_sha256"), "Record the original SIFT1M archive hash")
    registration = check.load(args.registration) if args.registration else None
    if registration is not None:
        for field in ("query_qps_min", "read_p99_ms_max", "write_p99_ms_max",
                      "write_amplification_max", "rejected_fraction_max",
                      "pending_writes_max", "drain_ms_max", "merge_backlog_bytes_max"):
            check.require(type(registration.get(field)) in (float, int) and
                          np.isfinite(registration[field]) and registration[field] >= 0,
                          f"Record a valid threshold for {field}")
        check.require(bool(registration.get("registered_at")), "Missing registration timestamp")
    fx.dump(run / "registration.json", {
        "run": args.run_id, "source": source, "initial_raw_bytes": count * dimension * 4,
        "percent": args.percent, "theoretical_bytes": theoretical,
        "actual_online_commit_bytes": limit_mib * MIB, "actual_recovery_commit_bytes": limit_mib * MIB,
        "build_commit_bytes": args.build_mib * MIB, "fixture_override": args.fixture_mib is not None,
        "formal": args.formal, "thresholds": registration,
    })
    total = fx.planned(args.duration_ms * 1_000_000, args.rate)
    write_count = total * (100 - args.read_percent) // 100
    check.require(total > 10 and (args.read_percent == 100 or write_count >= 2), "Trace is too short")
    if args.formal and write_count:
        check.require(total % (20 if args.read_percent == 95 else 10) == 0 and
                      write_count % 2 == 0, "Rate and duration must produce the exact registered fractions")
    positions = [((2 * i + 1) * total) // (2 * write_count) for i in range(write_count)]
    if agent_workload:
        burst_window = args.rate * args.hotspot_seconds
        groups = {}
        for position in positions:
            groups.setdefault(position // burst_window, []).append(position)
        positions = []
        for group, arrivals in groups.items():
            start = group * burst_window
            width = min(burst_window, total - start)
            burst = max(len(arrivals), width // 3)
            positions.extend(start + ((2 * i + 1) * burst) // (2 * len(arrivals))
                             for i in range(len(arrivals)))
        count_held_out = len(query_ids)
        appended = len(pool)
        check.require(int(max(query_ids)) <= 2**64 - 1 - appended, "No spare query IDs")
        added_ids = np.arange(appended, dtype="<u8") + int(max(query_ids)) + 1
        with (inputs / FILES["queries"]).open("ab") as queries, (
                inputs / FILES["query_ids"]).open("ab") as identifiers:
            queries.write(pool.tobytes())
            identifiers.write(added_ids.tobytes())
        query_ids = np.concatenate((query_ids, added_ids))
    slots = dict(zip(positions, range(write_count)))
    counts = Counter()
    purpose = {"schema_version": 1, "protocol_version": fx.PROTOCOL, "purpose": "measurement",
               "run_id": args.run_id}
    rng = np.random.Generator(np.random.PCG64(args.seed))
    recent = None
    max_id = int(ids[-1])
    check.require(max_id <= 2**64 - 1 - write_count, "No ID space remains for insertions")
    with (run / "trace.jsonl").open("x", encoding="utf-8", newline="\n") as trace, (
            inputs / "updates.f32").open("xb") as updates:
        # Retain the historical layout while it is smaller than the pool.
        # High-rate traces reference the same payload without duplicating it.
        reuse_payload_rows = write_count > len(pool)
        if reuse_payload_rows:
            pool.tofile(updates)
        for arrival in range(total):
            operation_id = f"op-{arrival}" if write_count else f"q-{arrival}"
            item = {**purpose, "arrival_index": arrival, "operation_id": operation_id}
            hotspot = arrival // max(1, args.rate * args.hotspot_seconds)
            if arrival in slots:
                payload = slots[arrival]
                if agent_workload:
                    width = min(128, count)
                    upsert_row = (hotspot * width + payload % width) % count
                    payload_index = (hotspot * 128 + payload % 128) % len(pool)
                else:
                    upsert_row = int(rng.integers(0, count))
                    payload_index = int(rng.integers(0, len(pool)))
                operation = "upsert" if payload % 2 else "insert"
                identifier = int(ids[upsert_row]) if payload % 2 else max_id + 1 + payload
                payload_row = payload_index if reuse_payload_rows else payload
                item.update(kind="write", operation=operation, id=str(identifier),
                            payload_row=str(payload_row))
                if not reuse_payload_rows:
                    updates.write(pool[payload_index].tobytes())
                recent = payload_index
                counts[operation] += 1
            else:
                if agent_workload:
                    qrow = (count_held_out + recent if recent is not None and counts["query"] % 3 == 0
                            and write_count else (hotspot * 128 + counts["query"] % 128) % count_held_out)
                elif write_count:
                    qrow = int(rng.integers(0, len(query_ids)))
                else:
                    qrow = (args.seed + arrival) % len(query_ids)
                item.update(kind="query", query_id=str(int(query_ids[qrow])), query_row=str(qrow))
                counts["query"] += 1
            trace.write(json.dumps(item, separators=(",", ":")) + "\n")
    config = check.load(ROOT / "configs/examples/static-run.json")
    config.update(purpose)
    datasets = {key: f"inputs/{value}" for key, value in FILES.items() if key != "upserts"}
    datasets["updates"] = "inputs/updates.f32"
    dataset = config["dataset"]
    dataset.update(datasets, vector_count=str(count), query_count=str(len(query_ids)),
                   dimension=dimension,
                   sha256={key: check.digest(run / path) for key, path in datasets.items()})
    config["index"] = {"directory": "index", "build_id": args.run_id, "manifest_generation": "1"}
    config["trace"] = {"file": "trace.jsonl", "sha256": check.digest(run / "trace.jsonl"),
                       "operations": str(write_count), "queries": str(counts["query"]),
                       "seed": str(args.seed)}
    config["answers"] = {"file": "ground-truth.jsonl", "method": "exact_scan_float64"}
    engine = config["engine"]
    engine.update(directory="index", memory=memory(limit_mib * MIB * 4 // 5),
                  io_backend=args.backend, cache_policy=args.cache,
                  max_queries=args.workers, max_delta_segments=args.segment_budget,
                  max_prefetch_reads=args.prefetch,
                  preserve_base_on_merge=True, maintenance_settle_flush=not args.fixed_checkpoint,
                  checkpoint_trigger_vectors=args.checkpoint_rows)
    if args.maintenance == "disabled":
        engine["rebuild_memory"] = None
    else:
        engine["rebuild_memory"] = dict(engine["memory"])
    delta_slots = min(args.delta_slots, int(engine["memory"]["delta_bytes"]) // (dimension * 4 + 32))
    background_bytes = min(args.background_mib * MIB, int(engine["memory"]["workspace_bytes"]) - 1)
    engine["resources"].update(max_retained_delta_vectors=delta_slots, max_disk_segments=8,
                               background_workspace_bytes=str(background_bytes),
                               min_free_disk_bytes=str(128 * MIB))
    engine["read_scheduling"]["max_background_reads"] = args.background_reads
    config["workload"].update(target_ops_per_second=args.rate, workers=args.workers,
                              seed=str(args.seed), **{kind + "_fraction": counts[kind] / total
                              for kind in ("query", "insert", "upsert")})
    config["search"].update(candidate_limit=args.candidates, prefetch_blocks=args.prefetch)
    config["measurement"].update(warmup_ms=str(args.warmup_ms), duration_ms=str(args.duration_ms),
                                 sample_interval_ms=str(args.sample_ms))
    measurement = config["measurement"]
    result_slot_bytes = measurement["max_record_bytes"] + 32 * config["search"]["k"] + 1024
    measurement["result_queue_capacity"] = max(measurement["result_queue_capacity"],
                                                args.workers + 1)
    measurement["result_queue_bytes"] = str(max(int(measurement["result_queue_bytes"]),
                                                (args.workers + 1) * result_slot_bytes))
    fx.dump(run / "run-config.json", config)
    build = check.load(ROOT / "configs/examples/build-run.json")
    build.update(purpose="measurement", build_id=args.run_id)
    build["dataset"].update(vectors=datasets["vectors"], ids=datasets["ids"], dimension=dimension,
                            vector_count=str(count),
                            sha256={key: dataset["sha256"][key] for key in ("vectors", "ids")})
    build["native"].update(native_version=build["native"]["version"], max_degree=args.degree,
                           parameters=f"DiskANN R={args.degree} L={args.build_l} T={args.build_threads}")
    build["limits"].update(memory_limit_bytes=str(args.build_mib * MIB),
                           max_peak_commit_bytes=str(args.build_mib * MIB),
                           min_free_disk_bytes=str(128 * MIB))
    build["staging"]["directory"] = "index.staging"
    build["output"]["directory"] = "index"
    build["notes"] = ["DiskANN packed full-precision L2 graph; streamed FORMAT-1 conversion."]
    fx.dump(run / "build.json", build)
    return limit_mib, count, dimension, write_count


def public_truth(run, args):
    record = check.load(run / "registration.json")["source"]
    if record["group"] != "sift1m" or not record.get("nominal") or args.read_percent != 100:
        return None
    expected = args.dataset / "public-top10.u64"
    check.require(check.digest(expected) == record["public_top10_sha256"], "Public truth hash differs")
    truth = np.memmap(expected, dtype="<u8", mode="r").reshape(-1, 10)
    base = np.memmap(run / "inputs/base.f32", dtype="<f4", mode="r").reshape(-1, 128)
    queries = np.memmap(run / "inputs/queries.f32", dtype="<f4", mode="r").reshape(-1, 128)
    checked = set()
    tied_rows = 0
    for row in check.load_rows(run / "ground-truth.jsonl"):
        query = int(row["query_id"]) - 1
        if query in checked:
            continue
        checked.add(query)
        exact = [int(identifier) for identifier in row["top_k_ids"]]
        if set(exact) != set(truth[query]):
            def distances(identifiers):
                values = base[np.asarray(identifiers) - 1].astype(np.float64)
                return sorted(np.square(values - queries[query]).sum(axis=1))
            check.require(distances(exact) == distances(truth[query]),
                          f"Public truth has a different distance rank for query {query + 1}")
            tied_rows += 1
    # The timed run reports its coverage. A separate exact scan can check the
    # full public query set without dictating the configured arrival rate.
    result = {"queries_compared": len(checked), "public_queries": len(truth),
              "equivalent_tie_rows": tied_rows}
    fx.dump(run / "public-truth-check.json", result)
    return result


def metrics(report, counters, reads, writes, dimension):
    def latency(rows):
        values = sorted(int(row["completed_ns"]) - int(row["scheduled_ns"])
                        for row in rows if row["status"] == "ok")
        return {f"p{p}_ms": (values[(len(values) * p + 99) // 100 - 1] / 1e6 if values else None)
                for p in (50, 95, 99)}

    confirmed = [row for row in writes if row["status"] == "ok"]
    counts = counters["by_type"]
    io = counters["engine_counters"]
    physical_logical = sum(int(io[key]) for key in ("wal_bytes_written", "checkpoint_bytes_written",
                                                    "merge_bytes_written"))
    scheduled = sum(int(value["scheduled"]) for value in counts.values())
    seconds = int(counters["duration_ns"]) / 1e9
    return {"query_qps": report["window_completed_qps"],
            "insert_acks_per_sec": int(counts["insert"]["window_succeeded"]) / seconds,
            "upsert_acks_per_sec": int(counts["upsert"]["window_succeeded"]) / seconds,
            "read_latency": latency(reads), "write_latency": latency(writes),
            "write_amplification": physical_logical / (len(confirmed) * dimension * 4)
            if confirmed else None,
            "rejected_fraction": sum(int(value["rejected"]) for value in counts.values()) / scheduled,
            "drain_ms": int(counters["drain_ns"]) / 1e6,
            "sampled_peak_pending_writes": int(report["sampled_peak_pending_writes"]),
            "sampled_peak_merge_backlog_bytes": int(report["sampled_peak_merge_backlog_bytes"]),
            "by_type": counts, "engine_io": io,
            "confirmed_vector_bytes": len(confirmed) * dimension * 4,
            "resources": report.get("resources"), "read_path": report.get("read_path"),
            "maintenance": report.get("maintenance"),
            "trace_supply_ns": report.get("trace_supply_ns"),
            "arrival_lag_ns": report.get("arrival_lag_ns")}


def threshold_failures(measured, limits):
    if limits is None:
        return []
    failures = []
    if measured["query_qps"] < limits["query_qps_min"]:
        failures.append("query_qps_min")
    for name, actual in (("read_p99_ms_max", measured["read_latency"]["p99_ms"]),
                         ("write_p99_ms_max", measured["write_latency"]["p99_ms"]),
                         ("write_amplification_max", measured["write_amplification"]),
                         ("rejected_fraction_max", measured["rejected_fraction"]),
                         ("pending_writes_max", measured["sampled_peak_pending_writes"]),
                         ("merge_backlog_bytes_max", measured["sampled_peak_merge_backlog_bytes"]),
                         ("drain_ms_max", measured["drain_ms"])):
        if actual is not None and actual > limits[name]:
            failures.append(name)
    return failures


def disk_usage(run):
    total = index = 0
    for directory, _, files in os.walk(run):
        inside_index = Path(directory).relative_to(run).parts[:1] == ("index",)
        for name in files:
            try:
                size = (Path(directory) / name).stat().st_size
            except FileNotFoundError:
                continue
            total += size
            if inside_index:
                index += size
    return total, index


def launch(run, job, label, limit, timeout, command, watch_disk=False):
    metrics = run / (label + "-job.json")
    argv = [job, str(limit), str(timeout), metrics, *command]
    peak_logical = peak_index = 0
    samples = 0
    with (run / (label + ".log")).open("xb") as log, subprocess.Popen(
            list(map(str, argv)), stdin=subprocess.DEVNULL, stdout=log,
            stderr=subprocess.STDOUT, cwd=run) as proc:
        if watch_disk:
            while True:
                logical, index = disk_usage(run)
                peak_logical = max(peak_logical, logical)
                peak_index = max(peak_index, index)
                samples += 1
                if proc.poll() is not None:
                    break
                time.sleep(.05)
        code = proc.wait()
    if watch_disk:
        fx.dump(run / (label + "-disk.json"),
                {"peak_observed_logical_bytes": peak_logical,
                 "peak_observed_index_logical_bytes": peak_index,
                 "scope": "run directory and published index subtree",
                 "samples": samples, "sampling_sleep_ms": 50})
    check.require(code == 0, f"{label} failed; see {run / (label + '.log')}")
    measured = check.load(metrics)
    check.require(measured["limit_commit_bytes"] == limit * MIB and
                  measured["kernel_peak_job_commit_bytes"] <= limit * MIB,
                  f"{label} did not finish under the registered Job limit")
    return measured


def recovery(run, args, exe, job, limit, counters, writes):
    if any((row.get("error") or {}).get("write_effect") == "may_have_applied" for row in writes):
        raise check.ContractError("An uncertain write requires reconciliation before resuming writes")
    receipts = check.load_rows(run / "receipts.jsonl")
    check.require(receipts == [row for row in writes if row["status"] == "ok"],
                  "Receipt file disagrees with the write log")
    latest = {}
    for row in sorted(receipts, key=lambda row: int(row["sequence"])):
        latest[int(row["id"])] = {"id": row["id"], "sequence": row["sequence"],
                                  "payload_row": row["payload"]["row"]}
    check.require(latest, "No acknowledged writes are available for recovery")
    ledger = run / "latest-receipts.jsonl"
    fx.dump_rows(ledger, [{"latest_sequence": counters["measurement_end_sequence"]},
                          *(latest[identifier] for identifier in sorted(latest))])
    launch(run, job, "recover", limit, args.timeout,
           [exe, "--recover", run / "run-config.json", ledger,
            "--compact-delta", getattr(args, "compact_delta", "off")], watch_disk=True)
    report = run / "recover.log"
    check.require(report.stat().st_size > 0,
                  "Empty recovery report after successful exit; check the WAL before retrying")
    recovered = check.load(report)
    check.require(int(recovered["latest_sequence"]) == int(counters["measurement_end_sequence"]) and
                  int(recovered["checked_latest_ids"]) == len(latest) and
                  int(recovered["continued_sequence"]) == int(counters["measurement_end_sequence"]) + 1,
                  "Recovery evidence disagrees with the ledger")
    return recovered


def build_index(args, count, dimension):
    run = args.run
    job = args.binaries / "job_runner.exe"
    with (run / "inputs" / FILES["vectors"]).open("rb") as source, (
            run / "diskann-input.bin").open("xb") as target:
        target.write(struct.pack("<II", count, dimension))
        shutil.copyfileobj(source, target, MIB)
    launch(run, job, "diskann", args.build_mib, args.timeout,
           [args.diskann, "--data_type", "float", "--dist_fn", "l2",
            "--data_path", "diskann-input.bin", "--index_path_prefix", "vamana",
            "-R", args.degree, "-L", args.build_l, "-T", args.build_threads,
            "-B", args.diskann_search_gb, "-M", args.diskann_build_gb], watch_disk=True)
    graph = run / "vamana_disk.index"
    launch(run, job, "convert", args.build_mib, args.timeout,
           [args.binaries / "vector_build.exe", "--config", run / "build.json",
            "--report", run / "build-report.json", "--diskann-graph", graph,
            "--diskann-sha256", check.digest(graph)], watch_disk=True)


def execute(args):
    run = args.run
    limit, count, dimension, writes_expected = setup(args)
    if args.prepare_only:
        return
    if args.reuse_seed or args.export_seed:
        import initial_graph
    if args.reuse_seed:
        try:
            initial_graph.clone(args)
            if args.preflight:
                from phase1_capacity import validate_run
                validate_run(args)
        except (KeyError, ValueError, OSError, TypeError) as issue:
            fx.dump(run / "seed-rejection.json", {"error": str(issue)})
            raise
    else:
        build_index(args, count, dimension)
        if args.export_seed:
            initial_graph.seal(args)
            return
    try:
        launch(run, args.binaries / "job_runner.exe", "online", limit, args.timeout,
               [args.binaries / "vector_bench.exe", "--config", run / "run-config.json",
                "--output", run, "--job-metrics", run / "online-job.json",
                "--compact-delta", args.compact_delta,
                *(["--observe", args.observe] if args.observe else [])], watch_disk=True)
        finish(args, limit, dimension, writes_expected)
    finally:
        if args.reuse_seed:
            initial_graph.verify(args)
            fx.dump(run / "seed-after.json", {"verified_sha256": args.seed_sha256})


def finish(args, limit, dimension, writes_expected):
    run = args.run
    job = args.binaries / "job_runner.exe"
    exe = args.binaries / "vector_bench.exe"
    scores = check.evaluate(run, packed=True, generate_answers=True)
    counters = check.load(run / "counters.json")
    reads = check.load_rows(run / "queries.jsonl")
    writes = check.load_rows(run / "writes.jsonl")
    confirmed = [row for row in writes if row["status"] == "ok"]
    report = check.load(run / "summary.json")
    performance = metrics(report, counters, reads, writes, dimension)
    limits = check.load(run / "registration.json")["thresholds"]
    failures = threshold_failures(performance, limits)
    intervals = sorted((int(row["api_start_ns"]), int(row["completed_ns"])) for row in confirmed)
    max_end = cursor = overlap = 0
    for row in sorted((row for row in reads if row["status"] == "ok"),
                      key=lambda row: int(row["completed_ns"])):
        while cursor < len(intervals) and intervals[cursor][0] < int(row["completed_ns"]):
            max_end = max(max_end, intervals[cursor][1])
            cursor += 1
        overlap += max_end > int(row["api_start_ns"])
    recall = (scores.get("recall_at_k") or {}).get("mean")
    merges = int(report["compactions_completed"])
    recovered = recovery_error = None
    if writes_expected:
        try:
            recovered = recovery(run, args, exe, job, limit, counters, writes)
        except (check.ContractError, OSError, ValueError, KeyError) as error:
            recovery_error = str(error)
    gates = []
    if scores["verdict"] != "pass" or recall is None or recall < .85:
        gates.append("recall_or_evaluation")
    if args.formal and writes_expected and (overlap == 0 or merges < 3):
        gates.append("overlap_and_merges")
    if recovery_error:
        gates.append("recovery")
    summary = {"recall_at_10": recall, "read_write_overlapping_queries": overlap,
               "merge_count": merges, "confirmed_writes": len(confirmed), "recovery": recovered,
               "recovery_error": recovery_error, "evaluation_verdict": scores["verdict"],
               "performance": performance, "threshold_failures": failures,
               "gate_failures": gates,
               "public_truth": public_truth(run, args)}
    fx.dump(run / "competition.json", summary)
    print(json.dumps(summary), flush=True)
    check.require(not failures and not gates, f"Run missed gates: {failures + gates}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--dataset", type=Path)
    parser.add_argument("--synthetic-rows", type=int, default=16384)
    parser.add_argument("--dimension", type=int, choices=(128, 384), default=128)
    parser.add_argument("--percent", type=int, choices=(10, 15, 20), default=15)
    parser.add_argument("--fixture-mib", type=int)
    parser.add_argument("--build-mib", type=int, default=1024)
    parser.add_argument("--duration-ms", type=int, default=8000)
    parser.add_argument("--warmup-ms", type=int, default=0)
    parser.add_argument("--rate", type=int, default=20)
    parser.add_argument("--read-percent", type=int, choices=(80, 95, 100), default=80)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--hotspot-seconds", type=int, default=30)
    parser.add_argument("--sample-ms", type=int, default=100)
    parser.add_argument("--candidates", type=int, default=256)
    parser.add_argument("--delta-slots", type=int, default=512)
    parser.add_argument("--checkpoint-rows", type=int, default=16)
    parser.add_argument("--fixed-checkpoint", action="store_true")
    parser.add_argument("--segment-budget", type=int, default=3)
    parser.add_argument("--background-mib", type=int, default=8)
    parser.add_argument("--background-reads", type=int, default=8)
    parser.add_argument("--backend", choices=("synchronous", "windows_iocp"), default="synchronous")
    parser.add_argument("--cache", choices=("clock", "disabled"), default="clock")
    parser.add_argument("--prefetch", type=int, default=0)
    parser.add_argument("--maintenance", choices=("bounded", "disabled"), default="bounded")
    parser.add_argument("--degree", type=int, default=32)
    parser.add_argument("--build-l", type=int, default=64)
    parser.add_argument("--build-threads", type=int, default=2)
    parser.add_argument("--diskann-search-gb", type=float, default=.02)
    parser.add_argument("--diskann-build-gb", type=float, default=.25)
    parser.add_argument("--timeout", type=int, default=2400)
    parser.add_argument("--formal", action="store_true")
    parser.add_argument("--registration", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--prepare-only", action="store_true")
    mode.add_argument("--export-seed", action="store_true")
    mode.add_argument("--reuse-seed", type=Path)
    parser.add_argument("--seed-sha256")
    parser.add_argument("--compact-delta", choices=("off", "on"), default="off")
    parser.add_argument("--seed-converter", type=Path)
    parser.add_argument("--observe", choices=("events", "detail"))
    parser.add_argument("--preflight", type=Path)
    parser.add_argument("--negative-control", action="store_true")
    parser.add_argument("--build-type", choices=("Debug", "Release"), default="Release")
    parser.add_argument("--binaries", type=Path)
    parser.add_argument("--diskann", type=Path)
    args = parser.parse_args()
    if args.seed_converter and not args.reuse_seed:
        parser.error("--seed-converter requires --reuse-seed")
    if bool(args.seed_sha256) != bool(args.reuse_seed) or (args.preflight and not args.reuse_seed):
        parser.error("Use --reuse-seed and --seed-sha256 together for preflight or reuse")
    if args.negative_control and not args.preflight:
        parser.error("Negative controls require --preflight")
    if min(args.rate, args.hotspot_seconds, args.duration_ms, args.workers) <= 0 or args.warmup_ms < 0:
        parser.error("rate, duration, workers and hotspot duration must be positive")
    if args.dataset and args.read_percent == 100 and args.rate * args.duration_ms % 1000:
        parser.error("Use a whole number of scheduled queries")
    args.run = args.run.resolve()
    args.binaries = (args.binaries or ROOT / "build/windows" / args.build_type).resolve()
    args.diskann = (args.diskann or ROOT / "build/deps/DiskANN/x64/Release/build_disk_index.exe").resolve()
    try:
        execute(args)
    except (check.ContractError, OSError, ValueError, KeyError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
