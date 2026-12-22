"""Serial, append-only local experiment. Resume only at a completed case boundary."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from initial_graph import digest, read, require
from phase1_capacity import preflight
from phase1_audit import dump, run_audit, table

ROOT = Path(__file__).resolve().parents[2]
FIXED = """--build-type Release --percent 15 --build-mib 4096 --build-threads 6
--degree 32 --build-l 64 --workers 8 --rate 24 --read-percent 80 --seed 20261128
--warmup-ms 0 --sample-ms 100 --backend windows_iocp --cache clock --prefetch 4
--candidates 64 --delta-slots 512 --maintenance bounded --fixed-checkpoint
--checkpoint-rows 96 --segment-budget 4 --background-reads 8""".split()
CASES = [("a1", 16, 240, "events"), ("a2", 16, 240, "detail"), ("a3", 16, 240, "events"),
         ("b8", 8, 240, "events"), ("b14", 14, 240, "events"),
         ("c16", 16, 1800, "events"), ("c14", 14, 1800, "events"),
         ("d8", 8, 1800, "events"), ("e14", 14, 1800, "detail")]
LIMITS = dict(query_qps_min=18.24, read_p99_ms_max=750, write_p99_ms_max=400,
              write_amplification_max=128, rejected_fraction_max=.01, pending_writes_max=16,
              drain_ms_max=2000, merge_backlog_bytes_max=71680)


def now():
    return datetime.now().astimezone().isoformat()


def execute(batch, name, cmd):
    free = shutil.disk_usage(batch).free
    require(free >= 15 * 2**30, "less than 15 GiB free; stop before creating another index")
    path = batch / "meta" / name
    argv = list(map(str, cmd))
    dump(path.with_suffix(".start.json"), dict(at=now(), free=free, argv=argv,
         command=subprocess.list2cmdline(argv)))
    print(now(), name, "started", flush=True)
    with path.with_suffix(".log").open("xb") as log:
        code = subprocess.call(argv, stdout=log, stderr=subprocess.STDOUT)
    dump(path.with_suffix(".exit.json"), dict(at=now(), code=code))
    print(now(), name, "exit", code, flush=True)
    return code


def driver(args, name, mib, ms, run):
    return [sys.executable, "-B", ROOT / "tools/benchmark/run-competition.py",
            "--dataset", args.dataset, "--binaries", args.batch / "build/Release",
            "--diskann", args.diskann, "--run", run, "--run-id", args.batch.name + "-" + name,
            "--duration-ms", ms, "--background-mib", mib, *FIXED]


def command(args, name, mib, seconds, mode, registration):
    batch = args.batch
    cmd = driver(args, name, mib, seconds * 1000, batch / "runs" / name)
    cmd += ["--reuse-seed", batch / "seed", "--seed-sha256", digest(batch / "seed/seed.json"),
            "--observe", mode, "--registration", registration, "--preflight", batch / "preflight"]
    if seconds == 1800:
        cmd.append("--formal")
        if mib == 8:
            cmd.append("--negative-control")
    return list(map(str, cmd))


def freeze(args):
    batch = args.batch
    paths = list((batch / "build/Release").glob("*.exe")) + [args.diskann, Path(sys.executable)]
    paths.extend(args.diskann.parent.glob("*.dll"))
    paths += [args.dataset / "dataset.json", batch / "seed/seed.json"]
    paths += [p for p in (batch / "preflight").rglob("*") if p.is_file()]
    git = ["git", "-C", str(ROOT)]
    def output(*argv):
        return subprocess.check_output(git + list(argv)).decode("utf-8").strip()
    changes = output("diff", "--name-only", "HEAD", "--", "src", "include", "tools", "evaluation",
                     "CMakeLists.txt", "configs").splitlines()
    changes += output("ls-files", "--others", "--exclude-standard", "--", "src", "include",
                      "tools", "evaluation", "configs").splitlines()
    for path in changes:
        paths.append(ROOT / path)
        if path.endswith((".cpp", ".hpp")):
            require((batch / "source" / path).read_text(encoding="utf-8") ==
                    (ROOT / path).read_text(encoding="utf-8"), "rebuild needed: " + path)
    return dict(head=output("rev-parse", "HEAD"), python=sys.version,
                files={str(path): digest(path) for path in paths})


def register(args):
    batch = args.batch
    path = batch / "registration.json"
    require(shutil.disk_usage(batch).free >= 75 * 2**30, "reserve 75 GiB for nine cases and faults")
    for mode in ("Debug", "Release"):
        require(any("100% tests passed" in log.read_text(encoding="utf-8", errors="replace")
                    for log in (batch / "meta").glob(mode + "-*-ctest.log")), "missing full " + mode)
    commands = {name: command(args, name, mib, sec, mode, path)
                for name, mib, sec, mode in CASES}
    commands["e16"] = command(args, "e16", 16, 1800, "detail", path)
    candidate = freeze(args)
    for filename in candidate["files"]:
        source = Path(filename)
        if source.is_relative_to(ROOT) and source.suffix in (".cpp", ".hpp", ".py"):
            dest = batch / "meta/changes" / source.relative_to(ROOT)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dest)
    record = dict(registered_at=now(), candidate=candidate, commands=commands, order=CASES,
                  toolchain=read(batch / "meta/seed.start.json"),
                  environment=dict(compiler="VS2022 x64; see meta/*-conf.log and build/CMakeCache.txt",
                                   OPENBLAS_NUM_THREADS=os.environ.get("OPENBLAS_NUM_THREADS")),
                  preflight=preflight(batch / "preflight"), **LIMITS,
                  stop=("Stop on identity, memory, receipt, snapshot or uncertain write issues. "
                        "Require qualifying short controls. D8 runs full duration even if saturated. "
                        "E14 for attribution; use E16 if only C16 passes."),
                  gates="phase1_audit.gates; formal here is a single round, never 3/3")
    dump(path, record)
    dump(batch / "registration.sha256.json", dict(sha256=digest(path)))


def aggregate(folder, rows):
    """Publish once per completed prefix, preserving old and interrupted reports."""
    final = folder / f"summary-{len(rows):02}.csv"
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        candidate = Path(tmp) / final.name
        table(candidate, rows)
        if final.exists():
            require(candidate.read_bytes() == final.read_bytes(), "prior summary differs")
        else:
            candidate.rename(final)


def resume(args):
    batch = args.batch
    path = batch / "registration.json"
    registration = read(path)
    results = {}
    for name, mib, seconds, mode in CASES:
        if name == "e14" and results.get("c14", {}).get("long") != "pass":
            if results.get("c16", {}).get("long") == "pass":
                name, mib = "e16", 16
            elif "c14" not in results:
                continue
        if name == "c16" and not all(results[k]["clean"] for k in ("a1", "a3")):
            continue
        if name == "c14" and not results["b14"]["clean"]:
            continue
        output = batch / "evidence" / name
        if not output.exists():
            require(digest(path) == read(batch / "registration.sha256.json")["sha256"]
                    and freeze(args) == registration["candidate"], "candidate changed; start a new batch")
            cmd = command(args, name, mib, seconds, mode, path)
            require(cmd == registration["commands"][name], "command mismatch")
            execute(batch, name, cmd)
            run = batch / "runs" / name
            summary = run_audit(run, output)
            dump(output / "hashes.json", {p.relative_to(run).as_posix(): digest(p)
                                         for p in run.rglob("*") if p.is_file()})
        else:
            require((output / "hashes.json").exists(), "incomplete prior case: " + name)
            summary = read(output / "summary.json")
        results[name] = summary
        print(json.dumps(summary), flush=True)
        aggregate(batch / "evidence", list(results.values()))
        if name != "d8":
            require(summary["correct"] == "pass" and not summary.get("io_errors"),
                    "stop for correctness review: " + name)
            if summary["failures"]:
                issues = read(output / "issues.json")
                require(all(r["error"]["code"] == "resource_exhausted" for r in issues["failures"]),
                        "unclassified failure: " + name)
        else:
            require(summary.get("uncertain") == 0, "negative control needs review")
        if args.through == name:
            break


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("prepare", "seed", "register", "run"))
    parser.add_argument("batch", type=Path)
    parser.add_argument("--dataset", type=Path, default=Path(
        "D:/recallflow-acceptance-98c2ecb177/sift1m-mirror"))
    parser.add_argument("--diskann", type=Path,
                        default=ROOT / "build/deps/DiskANN/x64/Release/build_disk_index.exe")
    parser.add_argument("--through")
    args = parser.parse_args()
    batch = args.batch.resolve()
    args.batch = batch
    os.environ["TEMP"] = os.environ["TMP"] = str(batch / "temp")
    if args.action == "prepare":
        for ms in (240000, 1800000):
            cmd = driver(args, str(ms), 8, ms, batch / "preflight" / str(ms))
            require(not execute(batch, "prepare-" + str(ms), cmd + ["--prepare-only"]), "prepare failed")
        dump(batch / "meta/capacity.json", preflight(batch / "preflight"))
    elif args.action == "seed":
        cmd = driver(args, "seed", 16, 1800000, batch / "seed")
        require(not execute(batch, "seed", cmd + ["--export-seed"]), "seed failed")
    elif args.action == "register":
        register(args)
    else:
        resume(args)


if __name__ == "__main__":
    main()
