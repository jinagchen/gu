"""Run the stage 8 measurement matrix.

Each cell is one configuration; each configuration is measured several times so
the report can show the spread rather than a single lucky run. Cells run one at
a time: two measured processes on the same machine would share the disk, the
page cache and the Job accounting, and the numbers would stop being comparable.

Usage:
    python tools/evaluation/stage8-matrix.py --root D:/agent-io-stage8/matrix \
        --repeat 3
    python tools/evaluation/stage8-matrix.py --root ... --only main --dry-run

The matrix is deliberately not a full factorial. It covers one axis at a time
around a fixed centre point, which is what the protocol asks for: screen with a
small matrix, then run the combinations that can still explain something.
"""

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNNER = Path(__file__).resolve().parent / "stage8-run.py"

DURATION_MS = 6000
# The measurement window starts warm: an unwarmed run puts the first cold index
# reads inside the window and the tail percentiles then describe the cold start
# instead of the steady state.
WARMUP_MS = 2000
# Held with headroom by every cell in the matrix: 200 ops/s with a 80:20 mix
# already rejects at the client queue, and a saturated cell cannot isolate the
# effect of the memory budget it is supposed to measure. The rejection boundary
# is measured separately and reported as capacity.
RATE = 150.0
VECTORS = 4096
DIMENSION = 128
SEGMENTS = 2
# Forces the flush/merge paths to run several times inside one window. The
# engine default (half the delta slot capacity) is never reached in 12 s, and a
# run without maintenance cannot say anything about maintenance.
CHECKPOINT_VECTORS = 48


def cell(label, group, memory_mib=256, write_fraction=0.0, workers=4,
         profile="uniform", cache_mib=0, note=""):
    return {"label": label, "group": group, "memory_mib": memory_mib,
            "write_fraction": write_fraction, "workers": workers,
            "profile": profile, "cache_mib": cache_mib, "note": note}


def build_matrix():
    cells = []
    # Main axis: memory budget x write fraction at a fixed concurrency.
    for memory in (128, 256, 512):
        for fraction, name in ((0.0, "rw100"), (0.05, "rw95"), (0.2, "rw80")):
            cells.append(cell(f"main-mem{memory}-{name}", "main", memory_mib=memory,
                              write_fraction=fraction,
                              note="memory budget and mixed ratio, four workers"))
    # Concurrency sweep at the centre memory budget and the heaviest writes.
    for workers in (1, 2, 8):
        cells.append(cell(f"conc-w{workers}-rw80", "concurrency", workers=workers,
                          write_fraction=0.2,
                          note="worker count at 256 MiB, 80:20 mix"))
    # Load shape: hotspot migration and write-density bursts.
    for profile in ("hotspot", "burst"):
        for fraction, name in ((0.05, "rw95"), (0.2, "rw80")):
            cells.append(cell(f"shape-{profile}-{name}", "shape", profile=profile,
                              write_fraction=fraction,
                              note="load shape against the uniform trace"))
    # Cache budget at a fixed total: the only axis that can make the read path
    # fall out of its working set, since the graph of this fixture fits in the
    # default share of any budget in the memory sweep.
    for cache in (4, 8, 16):
        cells.append(cell(f"cache-{cache}mib-rw80", "cache", write_fraction=0.2,
                          cache_mib=cache,
                          note="cache budget against a 16 MiB graph"))
    return cells


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", default="", help="run only groups containing this text")
    parser.add_argument("--label", default="", help="run only labels containing this text")
    parser.add_argument("--rate", type=float, default=RATE)
    parser.add_argument("--duration-ms", type=int, default=DURATION_MS)
    parser.add_argument("--warmup-ms", type=int, default=WARMUP_MS)
    parser.add_argument("--checkpoint-vectors", type=int, default=CHECKPOINT_VECTORS)
    parser.add_argument("--binary-dir", type=Path, default=ROOT / "build/windows/Release")
    parser.add_argument("--python", default=sys.executable)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)

    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    cells = [item for item in build_matrix()
             if (not args.only or args.only in item["group"])
             and (not args.label or args.label in item["label"])]
    if not cells:
        raise SystemExit("no cell matches the filters")

    plan = []
    for item in cells:
        for repetition in range(1, args.repeat + 1):
            plan.append((item, repetition))
    if args.dry_run:
        for item, repetition in plan:
            print(f"{item['label']}-r{repetition}: mem={item['memory_mib']} "
                  f"write={item['write_fraction']} workers={item['workers']} "
                  f"profile={item['profile']}")
        print(f"{len(plan)} runs, about {len(plan) * 60 / 60:.0f} minutes")
        return 0

    journal = root / "matrix.json"
    records = []
    if journal.exists():
        records = json.loads(journal.read_text(encoding="utf-8")).get("runs", [])
    started = time.time()
    failures = 0
    for position, (item, repetition) in enumerate(plan, 1):
        label = f"{item['label']}-r{repetition}"
        output = root / label
        if (output / "cell.json").exists():
            print(f"[{position}/{len(plan)}] {label}: already complete, skipped")
            continue
        command = [
            args.python, str(RUNNER), "--output", str(output), "--label", label,
            "--profile", item["profile"],
            "--write-fraction", str(item["write_fraction"]),
            "--workers", str(item["workers"]),
            "--rate", str(args.rate), "--duration-ms", str(args.duration_ms),
            "--warmup-ms", str(args.warmup_ms),
            "--checkpoint-vectors", str(args.checkpoint_vectors),
            "--cache-mib", str(item.get("cache_mib", 0)),
            "--memory-mib", str(item["memory_mib"]),
            "--vectors", str(VECTORS), "--dimension", str(DIMENSION),
            "--max-delta-segments", str(SEGMENTS),
            "--binary-dir", str(args.binary_dir),
        ]
        print(f"[{position}/{len(plan)}] {label}: running", flush=True)
        completed = subprocess.run([str(part) for part in command],
                                   capture_output=True, text=True, errors="replace")
        (root / f"{label}.log").write_text(
            (completed.stdout or "") + (completed.stderr or ""),
            encoding="utf-8", newline="\n")
        if completed.returncode != 0:
            failures += 1
            print(f"  {label}: FAILED, see {root / (label + '.log')}")
            continue
        cell_record = json.loads((output / "cell.json").read_text(encoding="utf-8"))
        cell_record["group"] = item["group"]
        cell_record["repetition"] = repetition
        cell_record["note"] = item["note"]
        records.append(cell_record)
        journal.write_text(json.dumps({"runs": records}, indent=2) + "\n",
                           encoding="utf-8", newline="\n")
        verdict = cell_record["evaluation"]["verdict"]
        recall = cell_record["evaluation"]["recall_mean"]
        print(f"  {label}: verdict={verdict} recall={recall}", flush=True)

    elapsed = time.time() - started
    print(f"{len(plan)} planned, {failures} failed, {elapsed / 60:.1f} minutes")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
