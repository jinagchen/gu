"""Stage 8 fixture: a mixed EVAL-1.1 run directory with a chosen load profile.

The static fixture gives a query-only trace at a constant arrival rate. A stage
8 cell needs three things it does not provide:

* a fixed write fraction (5% or 20%) that the checker can verify exactly,
* a query pattern that can drift between vector clusters (hotspot migration),
* a write pattern whose writes cluster into short bursts instead of spreading
  evenly (write-density burst; the arrival rate itself stays constant because
  the C++ runner schedules every event on one open-loop clock).

Everything here is deterministic (SplitMix64, LF endings, float32 little
endian) so two invocations with the same arguments produce identical hashes.
The trace fixes request identity and arrival order only. Receipts and query
snapshots still come from the measured run, as INDEX-B-1.1 requires.

Usage:
    python tools/evaluation/stage8-fixture.py --output D:/runs/cell-01 \
        --profile hotspot --write-fraction 0.2 --workers 4
"""

import argparse
import contextlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from evaluation import static_fixture as fixture  # noqa: E402

PROFILES = ("uniform", "hotspot", "burst")
BURST_WINDOWS = ((0.10, 0.22), (0.42, 0.54), (0.74, 0.86))


def write_slots(count, writes, profile):
    """Return the arrival ordinals that carry a write.

    uniform spreads writes with a Bresenham step so the count is exact and the
    gaps differ by at most one. burst confines every write to three short
    windows and spreads it evenly inside each window.
    """
    if writes <= 0:
        return []
    if writes >= count:
        return list(range(count))
    slots = []
    if profile == "burst":
        per_window = [writes // len(BURST_WINDOWS)] * len(BURST_WINDOWS)
        for index in range(writes - sum(per_window)):
            per_window[index] += 1
        for (start, end), share in zip(BURST_WINDOWS, per_window):
            low = int(round(start * count))
            high = int(round(end * count))
            span = high - low
            if share > span:
                raise SystemExit("burst window is too short for the requested write count")
            for index in range(share):
                slots.append(low + (2 * index + 1) * span // (2 * share))
        return sorted(slots)
    accumulator = 0
    for ordinal in range(count):
        accumulator += writes
        if accumulator >= count:
            slots.append(ordinal)
            accumulator -= count
    return slots


def perturb(rng, source, scale):
    return [fixture.F32.unpack(fixture.F32.pack(value + (rng.unit() - 0.5) * scale))[0]
            for value in source]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--vectors", type=int, default=4096)
    parser.add_argument("--dimension", type=int, default=128)
    parser.add_argument("--clusters", type=int, default=16)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--candidate-limit", type=int, default=128)
    parser.add_argument("--ops-per-second", type=float, default=15.0)
    parser.add_argument("--duration-ms", type=int, default=6000)
    parser.add_argument("--write-fraction", type=float, default=0.0)
    parser.add_argument("--profile", choices=PROFILES, default="uniform")
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--memory-mib", type=int, default=256)
    parser.add_argument("--cache-mib", type=int, default=0,
                        help="0 keeps the fixture default of 40%% of total memory")
    parser.add_argument("--io-backend", choices=("synchronous", "windows_iocp"),
                        default="windows_iocp")
    parser.add_argument("--prefetch-blocks", type=int, default=4)
    parser.add_argument("--sample-interval-ms", type=int, default=250)
    parser.add_argument("--warmup-ms", type=int, default=0)
    parser.add_argument("--delta-vectors", type=int, default=24576)
    parser.add_argument("--max-delta-segments", type=int, default=2,
                        help="merge once the segment count exceeds this budget")
    parser.add_argument("--checkpoint-vectors", type=int, default=48,
                        help="flush the delta after this many published writes; the engine "
                             "default would never be reached inside one measurement window")
    parser.add_argument("--merge-min-bytes", type=int, default=0,
                        help="0 merges every eligible segment set")
    parser.add_argument("--background-workspace-mib", type=int, default=0,
                        help="declared working set for one background segment write")
    parser.add_argument("--seed", type=int, default=20261129)
    parser.add_argument("--run-id", default="stage8-cell")
    args = parser.parse_args(argv)

    if not 0.0 <= args.write_fraction < 1.0:
        raise SystemExit("write fraction must be in [0, 1)")
    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        raise SystemExit(f"refusing to reuse a non-empty output directory: {output}")
    output.mkdir(parents=True, exist_ok=True)

    # The static fixture owns the base vectors, query vectors, build.json and
    # the run config skeleton. Its trace is replaced below.
    rate = max(1, int(round(args.ops_per_second)))
    with contextlib.redirect_stdout(io.StringIO()):
        fixture.main([
            "--output", str(output), "--vectors", str(args.vectors),
            "--dimension", str(args.dimension), "--clusters", str(args.clusters),
            "--k", str(args.k), "--candidate-limit", str(args.candidate_limit),
            "--ops-per-second", str(rate), "--duration-ms", str(args.duration_ms),
            "--sample-interval-ms", str(args.sample_interval_ms),
            "--seed", str(args.seed), "--run-id", args.run_id,
        ])

    config = json.loads((output / "run-config.json").read_text(encoding="utf-8"))
    duration_ns = args.duration_ms * 1_000_000
    count = fixture.planned(duration_ns, rate)
    # Cluster membership is scattered by the generator instead of following the
    # row number. `row % clusters` aliases with any evenly spaced entry seed, so
    # a whole cluster can end up with no seed at all and every query in it
    # answers from the wrong region. Real data does not lay clusters out by row
    # number, and the measurement should not inherit that artefact.
    base_rng = fixture.SplitMix64(args.seed ^ 0xBEEF)
    centers = [[fixture.F32.unpack(fixture.F32.pack(base_rng.unit() * 2.0 - 1.0))[0]
                for _ in range(args.dimension)] for _ in range(args.clusters)]
    base_rows = []
    for _ in range(args.vectors):
        center = centers[base_rng.below(args.clusters)]
        base_rows.append([fixture.F32.unpack(fixture.F32.pack(
            center[axis] + (base_rng.unit() - 0.5) * 0.02))[0]
            for axis in range(args.dimension)])
    fixture.write_f32(output / "inputs/base.f32", base_rows)
    base_ids = [1000 + 7 * index for index in range(args.vectors)]

    writes = int(round(count * args.write_fraction))
    slots = write_slots(count, writes, args.profile)
    write_set = set(slots)

    rng = fixture.SplitMix64(args.seed ^ 0x5A17)
    # Pass one decides the arrival shape. Query events are numbered in arrival
    # order and each one owns a query vector row, so ``query_count`` below is
    # the number of query events and the three declared fractions sum to one.
    updates, trace_rows = [], []
    write_index = 0
    query_index = 0
    insert_count = 0
    upsert_count = 0
    for ordinal in range(count):
        common = {
            "schema_version": 1,
            "protocol_version": fixture.PROTOCOL,
            "purpose": "measurement",
            "run_id": args.run_id,
            "arrival_index": ordinal,
        }
        if ordinal in write_set:
            is_insert = write_index % 2 == 0
            source = base_rows[rng.below(args.vectors)]
            updates.append(perturb(rng, source, 0.02))
            if is_insert:
                identifier = 900000 + insert_count
                insert_count += 1
                operation = "insert"
            else:
                identifier = base_ids[rng.below(args.vectors)]
                upsert_count += 1
                operation = "upsert"
            trace_rows.append({**common, "kind": "write",
                               "operation_id": f"w-{write_index}",
                               "operation": operation, "id": str(identifier),
                               "payload_row": str(write_index)})
            write_index += 1
        else:
            # A query-only run never reads the trace: the runner picks rows with
            # its own seed formula, so the trace must name the same row.
            row = ((args.seed % count + ordinal % count) % count
                   if writes == 0 else query_index)
            trace_rows.append({**common, "kind": "query",
                               "operation_id": f"q-{query_index}",
                               "query_id": str(5000 + 3 * row),
                               "query_row": str(row)})
            query_index += 1

    query_count = query_index
    if writes == 0 and query_count != count:
        raise SystemExit("query-only cell must schedule exactly one query per arrival")

    # Pass two builds the query payloads on their own stream, so the row count
    # above stays independent of how many vectors are needed here.
    qrng = fixture.SplitMix64(args.seed ^ 0x7C3D)
    query_rows = []
    for row in range(query_count):
        if args.profile == "hotspot":
            phase = min(2, row * 3 // max(1, query_count))
            band = max(1, args.clusters // 3)
            cluster = (phase * band + qrng.below(band)
                       if qrng.unit() < 0.8 else qrng.below(args.clusters))
            stride = max(1, args.clusters // band)
            member = qrng.below(max(1, args.vectors // args.clusters))
            source = (cluster + member * stride) % args.vectors
        else:
            source = qrng.below(args.vectors)
        query_rows.append(perturb(qrng, base_rows[source], 0.01))
    query_ids = [5000 + 3 * index for index in range(query_count)]
    fixture.write_f32(output / "inputs/queries.f32", query_rows)
    fixture.write_u64(output / "inputs/query.ids.u64", query_ids)

    fixture.write_f32(output / "inputs/updates.f32", updates)
    fixture.dump_rows(output / "trace.jsonl", trace_rows)
    (output / "ground-truth.jsonl").write_text("", encoding="utf-8", newline="\n")

    config["run_id"] = args.run_id
    config["index"]["build_id"] = "stage8-build-001"
    config["dataset"].update(
        vector_count=str(args.vectors), query_count=str(query_count),
        dimension=args.dimension, metric="squared_l2")
    config["dataset"]["sha256"] = {
        "vectors": fixture.digest(output / "inputs/base.f32"),
        "ids": fixture.digest(output / "inputs/base.ids.u64"),
        "queries": fixture.digest(output / "inputs/queries.f32"),
        "query_ids": fixture.digest(output / "inputs/query.ids.u64"),
        "updates": fixture.digest(output / "inputs/updates.f32"),
    }
    config["trace"] = {
        "file": "trace.jsonl",
        "sha256": fixture.digest(output / "trace.jsonl"),
        "operations": str(writes),
        "queries": str(query_count),
        "seed": str(args.seed),
        "update_distribution": "uniform_existing_and_new",
        "snapshot_policy": {"mode": "committed_prefix", "min_distinct_snapshots": 2,
                            "max_queries_per_snapshot": max(1, query_count)},
    }
    config["answers"] = {"file": "ground-truth.jsonl", "method": "exact_scan_float64"}

    total_bytes = args.memory_mib * (1 << 20)
    if total_bytes < (64 << 20):
        raise SystemExit("memory budget must be at least 64 MiB")
    cache_bytes = args.cache_mib * (1 << 20) if args.cache_mib else total_bytes * 30 // 100
    delta_bytes = total_bytes // 5
    metadata_bytes = total_bytes // 5
    workspace_bytes = total_bytes * 25 // 100
    reserve_bytes = total_bytes - cache_bytes - delta_bytes - metadata_bytes - workspace_bytes
    if reserve_bytes < 0:
        raise SystemExit("cache budget leaves no reserve inside the total memory budget")
    engine = config["engine"]
    engine["directory"] = "index"
    engine["io_backend"] = args.io_backend
    engine["cache_policy"] = "clock"
    engine["memory"] = {
        "total_bytes": str(total_bytes),
        "cache_bytes": str(cache_bytes),
        "delta_bytes": str(delta_bytes),
        "metadata_bytes": str(metadata_bytes),
        "workspace_bytes": str(workspace_bytes),
        "reserve_bytes": str(reserve_bytes),
    }
    # Maintenance is opt-in: without a declared rebuild budget the engine runs
    # nothing behind the caller's back. Every stage 8 cell declares one so the
    # background checkpoint and merge paths are exercised during measurement.
    # The parser requires the rebuild budget to repeat the total exactly; the
    # workspace inside it is what a checkpoint or merge may allocate.
    engine["rebuild_memory"] = dict(engine["memory"])
    engine["resources"]["max_retained_delta_vectors"] = args.delta_vectors
    engine["max_delta_segments"] = args.max_delta_segments
    engine["checkpoint_trigger_vectors"] = args.checkpoint_vectors
    engine["merge_min_bytes"] = str(args.merge_min_bytes)
    background_mib = args.background_workspace_mib or max(8, args.memory_mib * 25 // 100 - 1)
    engine["resources"]["background_workspace_bytes"] = str(background_mib << 20)
    engine["max_queries"] = args.workers
    config["search"]["prefetch_blocks"] = args.prefetch_blocks
    config["workload"] = {
        "mode": "open_loop",
        "target_ops_per_second": float(rate),
        "workers": args.workers,
        "client_queue_capacity": 128,
        "client_queue_bytes": "1048576",
        "query_fraction": query_count / count,
        "insert_fraction": insert_count / count,
        "upsert_fraction": upsert_count / count,
        "seed": str(args.seed),
    }
    config["measurement"].update(
        warmup_ms=str(args.warmup_ms), duration_ms=str(args.duration_ms),
        drain_timeout_ms="30000", sample_interval_ms=str(args.sample_interval_ms))
    fixture.dump(output / "run-config.json", config)

    build = json.loads((output / "build.json").read_text(encoding="utf-8"))
    build["build_id"] = "stage8-build-001"
    build["dataset"]["sha256"] = {
        "vectors": config["dataset"]["sha256"]["vectors"],
        "ids": config["dataset"]["sha256"]["ids"],
    }
    build["output"]["generation"] = "1"
    fixture.dump(output / "build.json", build)

    print(json.dumps({
        "run_directory": str(output),
        "profile": args.profile,
        "vectors": args.vectors, "dimension": args.dimension,
        "events": count, "queries": query_count, "writes": writes,
        "inserts": insert_count, "upserts": upsert_count,
        "write_fraction": writes / count if count else 0.0,
        "workers": args.workers, "memory_mib": args.memory_mib,
        "io_backend": args.io_backend,
        "trace_sha256": config["trace"]["sha256"],
    }, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
