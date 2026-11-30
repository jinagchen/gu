"""Build independent exact answers for a measured stage 8 run.

The run records the snapshot each query actually saw. This script replays the
successful write receipts up to that snapshot and computes top-K by brute force
over the base vectors plus every write visible at that point. It never calls the
engine, and it is allowed to run after the measurement window closes: the
answers cost CPU time that must not compete with the measured process.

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
    values = np.frombuffer(raw, dtype="<f4").astype(np.float64)
    return values.reshape(rows, dimension)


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
    base = read_matrix(run / config["dataset"]["vectors"], vectors, dimension)
    payload = read_matrix(run / config["dataset"]["updates"],
                          (run / config["dataset"]["updates"]).stat().st_size
                          // (dimension * 4), dimension)
    query_rows = int(config["dataset"]["query_count"])
    queries = read_matrix(run / config["dataset"]["queries"], query_rows, dimension)

    writes = []
    for line in (run / "writes.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("status") != "ok":
            continue
        writes.append((int(row["sequence"]), row["operation"], int(row["id"]),
                       int(row["payload"]["row"])))
    writes.sort()

    observed = {}
    for line in (run / "queries.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row.get("status") != "ok":
            continue
        snapshot = int(row["snapshot_sequence"])
        observed.setdefault(snapshot, []).append(row)

    base_positions = {int(identifier): index for index, identifier in enumerate(base_ids.tolist())}

    # The query vector is addressed by the query ID file, not by row order.
    query_ids = np.frombuffer((run / config["dataset"]["query_ids"]).read_bytes(),
                              dtype="<u8").astype(np.uint64)
    query_positions = {int(identifier): index for index, identifier in enumerate(query_ids.tolist())}

    answers = []
    for snapshot in sorted(observed):
        state_ids = base_ids.copy()
        state = base.copy()
        appended_ids, appended_vectors = [], []
        for sequence, operation, identifier, row in writes:
            if sequence > snapshot:
                break
            index = base_positions.get(identifier)
            if index is not None and operation == "upsert":
                state[index] = payload[row]
            elif index is None:
                appended_ids.append(identifier)
                appended_vectors.append(payload[row])
        if appended_ids:
            state_ids = np.concatenate([state_ids, np.array(appended_ids, dtype=np.uint64)])
            state = np.concatenate([state, np.array(appended_vectors, dtype=np.float64)])
        live = len(state_ids)
        for query in observed[snapshot]:
            position = query_positions[int(query["query_id"])]
            distance = ((state - queries[position]) ** 2).sum(axis=1)
            order = np.lexsort((state_ids, distance))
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
