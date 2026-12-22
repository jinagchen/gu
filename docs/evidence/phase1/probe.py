"""Separate, pre-registered Get-only check. Never retries the failed continuation."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/benchmark"))
from phase1 import digest, dump, now, read, require
from initial_graph import inventory
from inspect_run import read_lines, verify_writes


def run(batch, dest, boost):
    src = batch / "runs/d8"
    hashes = read(batch / "evidence/d8/hashes.json")
    require(not dest.is_relative_to(batch) and not dest.exists(), "use a new independent batch")
    require(shutil.disk_usage(batch).free > 15 * 2**30, "insufficient disk space")
    dest.mkdir()
    (dest / "temp").mkdir()
    os.environ["TEMP"] = os.environ["TMP"] = str(dest / "temp")
    for name in ("probe.cmd", "verify_latest.cpp", "probe.py"):
        shutil.copyfile(Path(__file__).with_name(name), dest / name)
    build = [str(dest / "probe.cmd"), str(batch), str(boost)]
    with (dest / "build.log").open("xb") as log:
        subprocess.run(build, cwd=dest, check=True, stdout=log, stderr=subprocess.STDOUT)
    for name in ("index", "inputs"):
        shutil.copytree(src / name, dest / name, copy_function=shutil.copyfile)
        for key, info in inventory(dest / name).items():
            require(hashes[name + "/" + key] == info["sha256"], "bad copied input")
    for name in ("run-config.json", "latest-receipts.jsonl", "trace.jsonl"):
        shutil.copyfile(src / name, dest / name)
        require(digest(dest / name) == hashes[name], "bad ledger/config")
    acks = [r for r in read_lines(src / "writes.jsonl") if r["status"] == "ok"]
    latest = verify_writes(src, acks, int(read(src / "counters.json")["measurement_end_sequence"]))
    job = batch / "build/Release/job_runner.exe"
    exe = dest / "verify_latest.exe"
    cmd = [str(job), "73", "2400", str(dest / "job.json"), str(exe)]
    files = [job, exe, dest / "verify_latest.cpp", dest / "probe.py", dest / "probe.cmd",
             batch / "build/vector_bench.dir/Release/config.obj",
             batch / "build/vector_bench.dir/Release/engine-target.obj",
             *sorted((batch / "build/Release").glob("agent_io_*.lib"))]
    require(digest(job) == read(batch / "registration.json")["candidate"]["files"][str(job)],
            "job binary changed")
    dump(dest / "registration.json", dict(at=now(), source=str(src), purpose="get_only",
         build=build, command=cmd, files={str(p): digest(p) for p in files},
         original_hashes=digest(batch / "evidence/d8/hashes.json"), end=len(acks), ids=latest))
    dump(dest / "registration.sha256.json", dict(sha256=digest(dest / "registration.json")))
    with (dest / "check.log").open("xb") as log:
        subprocess.run(cmd, cwd=dest, check=True, stdout=log, stderr=subprocess.STDOUT)
    metrics, checked = read(dest / "job.json"), read(dest / "check.log")
    require(metrics["exit_code"] == 0 and not metrics["timed_out"] and
            0 < metrics["kernel_peak_job_commit_bytes"] <= metrics["limit_commit_bytes"] == 73 << 20
            and checked["latest_sequence"] == len(acks) and checked["checked_latest_ids"] == latest
            and checked["continued_sequence"] is None, "invalid check")
    print(checked, metrics)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("batch", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--boost", type=Path,
                        default=Path("D:/rf-rc-20261210/offline-package/vendor/boost"))
    args = parser.parse_args()
    run(args.batch.resolve(), args.destination.resolve(), args.boost.resolve())
