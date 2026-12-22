"""Offline necessary bounds and instantaneous greedy projection, never a throughput test."""

from collections import Counter
from hashlib import sha256
import json
from math import isqrt
from pathlib import Path

MIB = 1 << 20
LONG_BODY = "4f9afc601482e0438acd103c8ce1b376d649f96d72ff2b538f4c16b653e6d09e"


def load(path):
    return json.loads(path.read_bytes())


def fingerprint(run, prefix=None):
    cfg = load(run / "run-config.json")
    data = (run / cfg["dataset"]["updates"]).read_bytes()
    width = cfg["dataset"]["dimension"] * 4
    body, resolved = sha256(), sha256()
    counts, writes = Counter(), []
    with (run / "trace.jsonl").open("rb") as stream:
        for i, line in enumerate(stream):
            row = json.loads(line)
            del row["run_id"]
            body.update(json.dumps(row, sort_keys=True, separators=(",", ":")).encode() + b"\n")
            counts[row.get("operation", row["kind"])] += 1
            payload = b""
            if row["kind"] == "write":
                writes.append(row["id"])
                start = int(row.pop("payload_row")) * width
                payload = data[start:start + width]
                if start < 0 or len(payload) != width:
                    raise ValueError("invalid payload row")
            if prefix is None or i < prefix:
                resolved.update(json.dumps(row, sort_keys=True).encode() + b"\n" + payload)
    return dict(body=body.hexdigest(), resolved_prefix=resolved.hexdigest(),
                counts=counts, writes=len(writes), distinct=len(set(writes))), writes


def slot_state(active, retiring, hard):
    free = hard - active - retiring
    return "checkpoint" if free >= 2 else "merge" if free == 1 else "reclaim"


def project(cfg, degree, ids, mib):
    engine = cfg["engine"]
    res = engine["resources"]
    if not engine["preserve_base_on_merge"] or engine["maintenance_settle_flush"]:
        raise ValueError("projection assumes preserved base and fixed captures")
    block, dim = engine["block_bytes"], cfg["dataset"]["dimension"]
    raw = (4 * dim + 7) // 8 * 8 + 4 + 4 * degree + 16
    row = (raw + block - 1) // block * block
    charge = row + 8 * dim + 5 * degree * 8 + 512
    workspace = int(engine["rebuild_memory"]["workspace_bytes"])
    budget = min(workspace, mib * MIB)
    by_memory = max(0, (budget - 2 * MIB) // charge)
    graph = isqrt(4_000_000_000 // dim)
    limit = min(by_memory, graph)
    hard = min(16, res["max_disk_segments"])
    delta = res["max_retained_delta_vectors"]
    batch = engine["checkpoint_trigger_vectors"]
    if not 0 < batch <= min(delta, limit) or not 3 <= engine["max_delta_segments"] < hard:
        raise ValueError("invalid capture or slot geometry")
    segments = []
    merges = emitted = 0
    blocked = None
    for end in range(batch, len(ids) + 1, batch):
        segments.append(set(ids[end - batch:end]))
        emitted += len(segments[-1])
        while True:
            active = 1 + len(segments)
            forced = slot_state(active, 0, hard) != "checkpoint"
            if not forced and active <= engine["max_delta_segments"]:
                break
            a, b = sorted(range(len(segments)), key=lambda j: len(segments[j]))[:2]
            if len(segments[a]) + len(segments[b]) > limit:
                if forced:
                    blocked = end
                break
            merged = segments[a] | segments[b]
            segments = [s for i, s in enumerate(segments) if i not in (a, b)] + [merged]
            merges += 1
            emitted += len(merged)
        if blocked:
            break
    upper = (hard - 2) * limit + delta
    return dict(background_mib=mib, row_bytes=row, charge=charge, workspace=workspace,
                per_query_ceiling=workspace // engine["max_queries"], graph_limit=graph,
                memory_limit=by_memory, limit=limit, optimistic_upper=upper,
                deficit=max(0, len(set(ids)) - upper), simulated_blocked_at=blocked,
                simulated_segments=list(map(len, segments)), simulated_merges=merges,
                simulated_output_rows=emitted)


def preflight(root):
    short, long = (root / str(ms) for ms in (240000, 1800000))
    first, _ = fingerprint(short)
    last, ids = fingerprint(long, sum(first["counts"].values()))
    if last["body"] != LONG_BODY or first["resolved_prefix"] != last["resolved_prefix"]:
        raise ValueError("unexpected body or payload-resolved prefix")
    cfg = load(long / "run-config.json")
    degree = load(long / "build.json")["native"]["max_degree"]
    return dict(short=first, long=last, input_bytes=sum(
        (long / cfg["dataset"][key]).stat().st_size for key in ("queries", "query_ids", "updates")),
        projections=[project(cfg, degree, ids, m) for m in (8, 14, 16)])


def validate_run(args):
    run = args.run
    cfg = load(run / "run-config.json")
    template = args.preflight / str(args.duration_ms)
    expected = load(template / "run-config.json")
    expected["run_id"] = args.run_id
    expected["trace"]["sha256"] = cfg["trace"]["sha256"]
    expected["index"]["build_id"] = load(run / "seed-copy.json")["build_id"]
    expected["engine"]["resources"]["background_workspace_bytes"] = str(args.background_mib * MIB)
    fp, ids = fingerprint(run)
    if (cfg != expected or fp != fingerprint(template)[0] or args.fixture_mib is not None
            or args.background_mib not in (8, 14, 16)):
        raise ValueError("effective inputs, trace or configuration differ from preflight")
    result = project(cfg, args.degree, ids, args.background_mib)
    if bool(result["deficit"]) != args.negative_control:
        raise ValueError("capacity deficit requires an explicit negative control")
    (run / "capacity.json").write_text(json.dumps(dict(
        trace=fp, negative_control=args.negative_control, **result), indent=2), encoding="utf-8")


if __name__ == "__main__":
    import sys
    print(json.dumps(preflight(Path(sys.argv[1])), indent=2))
