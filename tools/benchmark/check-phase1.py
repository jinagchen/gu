"""Integration regression against a newly sealed SIFT1M graph, outside timed groups."""

import argparse
import json
from pathlib import Path
import shutil
from types import SimpleNamespace

from initial_graph import digest, inventory, inspect_index, read, require, verify
from phase1 import ROOT, aggregate, driver, execute
from phase1_audit import check_ledger, gates, observations, terminals, overlap
from phase1_capacity import project, slot_state


def reject(fn, *args):
    try:
        fn(*args)
    except (ValueError, KeyError):
        return
    raise AssertionError("invalid input accepted by " + fn.__name__)


def rows(path):
    return [json.loads(line) for line in path.read_bytes().splitlines()]


def check_aggregate(test):
    prefixes = [dict(run="a1", clean=True), dict(run="a2", clean=False)]
    aggregate(test, prefixes[:1])
    initial = digest(test / "summary-01.csv")
    aggregate(test, prefixes)
    aggregate(test, prefixes[:1])  # Resume from the first completed case.
    reject(aggregate, test, [dict(run="a1", clean=False)])
    require(initial == digest(test / "summary-01.csv") and (test / "summary-02.csv").exists(),
            "a later case overwrote a completed prefix")


def check(args):
    batch, test = args.batch, args.batch / args.name
    test.mkdir()
    check_aggregate(test)
    seed = batch / "seed"
    record = read(seed / "seed.json")
    cfg = read(seed / "run-config.json")
    for mib in (8, 14, 16):
        projected = project(cfg, 32, ["1"] * 384, mib)
        cap, charge = projected["limit"], projected["charge"]
        require(cap * charge <= (mib - 2) << 20 < (cap + 1) * charge, "capacity boundary")
        require(projected["simulated_segments"] == [1, 1, 1], "same ID dedup")
    require(slot_state(6, 0, 8) == "checkpoint" and slot_state(6, 1, 8) == "merge"
            and slot_state(6, 2, 8) == "reclaim", "retired slots")
    require(overlap([dict(api_start_ns=0, completed_ns=5), dict(api_start_ns=3, completed_ns=9)],
                    [dict(api_start_ns=1, completed_ns=6), dict(api_start_ns=4, completed_ns=8)])
            == (2, 7), "overlap double counted")
    reject(verify, SimpleNamespace(reuse_seed=seed, seed_sha256="0" * 64))
    other = test / "other"
    shutil.copytree(seed / "index", other, copy_function=shutil.copyfile)
    args_meta = (read(seed / "build.json"), read(seed / "build-report.json"))
    outcomes = []
    for mode in ("events", "detail"):
        run = test / mode
        label = args.name + "-" + mode
        cmd = driver(args, label, 16, 5000, run) + [
            "--observe", mode, "--reuse-seed", seed, "--seed-sha256", digest(seed / "seed.json")]
        require(not execute(batch, label, cmd), "integration run failed")
        require(inventory(other) == record["index"] and (run / "seed-after.json").exists(),
                "another copy changed")
        trace, reads, writes, receipts, ledger = (rows(run / (f + ".jsonl")) for f in
            ("trace", "queries", "writes", "receipts", "latest-receipts"))
        c = read(run / "counters.json")
        require(not terminals(trace, reads, writes, c), "missing terminal")
        reject(terminals, trace, reads[:-1], writes, c)
        recovery = read(run / "recover.log")
        require(check_ledger(writes, receipts, ledger, recovery, 24) == 24, "ledger")
        reject(check_ledger, writes, receipts[:-1], ledger, recovery, 24)
        reject(check_ledger, writes, receipts, ledger, {}, 24)
        _, calls = observations(run, trace)
        require(len(calls) == (120 if mode == "detail" else 0), "unexpected sample count")
        outcomes.append(read(run / "competition.json")["evaluation_verdict"])
    require(outcomes == ["pass", "pass"], "diagnostics verdict drift")
    # Only damage the sacrificial copy.
    current = (other / "CURRENT").read_bytes()
    (other / "CURRENT").write_bytes(current.replace(b"manifest-1", b"manifest-2"))
    reject(inspect_index, other, *args_meta)
    (other / "CURRENT").write_bytes(current)
    (other / "wal").mkdir()
    (other / "wal/dirty.log").write_bytes(b"incomplete")
    reject(inspect_index, other, *args_meta)
    (other / "wal").rename(test / "dirty-wal")
    with next(other.rglob("graph.bin")).open("r+b") as graph:
        value = graph.read(1)[0]
        graph.seek(0)
        graph.write(bytes([value ^ 1]))
    reject(inspect_index, other, *args_meta)
    require(inventory(seed / "index") == record["index"], "seed changed")
    probe = dict(recall=.99, score="pass", latest_ids=8630, uncertain=0, overlap_ns=1,
                 missing=0, insert_ok=4320, upsert_ok=4320, review=False, qps=19.2,
                 read99=100, write99=10, wa=60, rejected_fraction=0, pending=1, drain_ms=10,
                 backlog=50000, failures=0, maintenance_errors=0, dropped=0, io_errors=0,
                 incomplete=False, queries=34560, acks=8640, window_acks=8554, merges=3,
                 negative_control=False, formal=True, seconds=1800)
    require(gates(probe)["long"] == "pass", "positive gate")
    for field, value in (("missing", 1), ("maintenance_errors", 1), ("window_acks", 8553),
                         ("uncertain", 1), ("dropped", 1), ("latest_ids", 8629)):
        require(gates({**probe, field: value})["long"] == "fail", field)
    print("PASS: isolation, guards, reservation/slot geometry, replay, clocks, gates")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("name")
    parser.add_argument("--dataset", type=Path, default=Path(
        "D:/recallflow-acceptance-98c2ecb177/sift1m-mirror"))
    parser.add_argument("--diskann", type=Path,
                        default=ROOT / "build/deps/DiskANN/x64/Release/build_disk_index.exe")
    check(parser.parse_args())
