"""Build independent exact answers for a measured stage 8 run.

The run records the snapshot each query actually saw. This script replays the
successful write receipts up to that snapshot and computes top-K by brute force
over the current vector for each visible ID. It never calls the engine and can
run after the measurement window closes to keep this work out of the measured
process.

The checker recomputes the same answers from the artifacts, so a wrong or
fabricated file is rejected rather than trusted.

Usage:
    python tools/evaluation/stage8-answers.py --run D:/runs/cell-01
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from evaluation import static_fixture as fixture  # noqa: E402

try:
    import numpy as np
except ImportError:  # pragma: no cover - the pinned environment has numpy
    np = None


def read_matrix(path, rows, dimension):
    raw = path.read_bytes()
    return np.frombuffer(raw, dtype="<f4").reshape(rows, dimension)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True, type=Path)
    args = parser.parse_args(argv)
    if np is None:
        raise SystemExit("numpy is required to build exact answers")

    run = args.run.resolve()
    config = json.loads((run / "run-config.json").read_text(encoding="utf-8"))
    dimension = config["dataset"]["dimension"]
    vectors = int(config["dataset"]["vector_count"])
    k = config["search"]["k"]

    base_ids = np.frombuffer((run / config["dataset"]["ids"]).read_bytes(),
                             dtype="<u8").astype(np.uint64)
    payload_path = run / config["dataset"]["updates"]
    payload = read_matrix(payload_path, payload_path.stat().st_size // (dimension * 4),
                          dimension)
    query_rows = int(config["dataset"]["query_count"])
    queries = read_matrix(run / config["dataset"]["queries"], query_rows, dimension)

    writes = []
    for line in (run / "writes.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("status") != "ok":
            continue
        writes.append((int(row["sequence"]), row["operation"], int(row["id"]),
                       int(row["payload"]["row"])))
    writes.sort(key=lambda write: write[0])

    observed = {}
    for line in (run / "queries.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("status") != "ok":
            continue
        snapshot = int(row["snapshot_sequence"])
        observed.setdefault(snapshot, []).append(row)

    positions = {identifier: index for index, identifier in enumerate(base_ids.tolist())}
    if len(base_ids) != vectors or len(positions) != vectors:
        raise SystemExit("Base ID file must contain one unique ID per vector")

    # Assign new IDs a row in write sequence order, and validate the full ledger.
    # Each snapshot then uses only the prefix of rows initialized by that point.
    previous_sequence = None
    for sequence, operation, identifier, _ in writes:
        if sequence == previous_sequence:
            raise SystemExit(f"Multiple successful writes at sequence {sequence}")
        previous_sequence = sequence
        if operation not in ("insert", "upsert"):
            raise SystemExit(f"Unexpected successful write operation {operation!r} at sequence {sequence}")
        if identifier not in positions:
            positions[identifier] = len(positions)
        elif operation == "insert":
            raise SystemExit(f"Successful insert repeats existing ID {identifier} at sequence {sequence}")

    state_ids = np.fromiter(positions, dtype=np.uint64, count=len(positions))
    state = np.empty((len(positions), dimension), dtype=np.float64)
    state[:vectors] = read_matrix(run / config["dataset"]["vectors"], vectors, dimension)

    # The query vector is addressed by the query ID file, not by row order.
    query_ids = np.frombuffer((run / config["dataset"]["query_ids"]).read_bytes(),
                              dtype="<u8").astype(np.uint64)
    query_positions = {int(identifier): index for index, identifier in enumerate(query_ids.tolist())}

    answers = []
    cursor = 0
    live = vectors
    for snapshot in sorted(observed):
        while cursor < len(writes) and writes[cursor][0] <= snapshot:
            _, _, identifier, row = writes[cursor]
            index = positions[identifier]
            state[index] = payload[row]
            live = max(live, index + 1)
            cursor += 1
        for query in observed[snapshot]:
            position = query_positions[int(query["query_id"])]
            distance = ((state[:live] - queries[position]) ** 2).sum(axis=1)
            order = np.lexsort((state_ids[:live], distance))
            chosen = order[:min(k, live)]
            answers.append({
                "schema_version": 1,
                "protocol_version": fixture.PROTOCOL,
                "purpose": "measurement",
                "run_id": config["run_id"],
                "operation_id": query["operation_id"],
                "query_id": query["query_id"],
                "snapshot_sequence": str(snapshot),
                "k": k,
                "live_vectors": str(live),
                "metric": "squared_l2",
                "method": "exact_scan_float64",
                "top_k_ids": [str(int(state_ids[index])) for index in chosen],
            })

    fixture.dump_rows(run / "ground-truth.jsonl", answers)
    print(json.dumps({"run": run.name, "answers": len(answers),
                      "snapshots": len(observed)}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
