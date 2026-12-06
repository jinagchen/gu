"""Build and run one RecallFlow performance suite on the Windows test machine."""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import platform
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
MAIN_REGISTRATION = "docs/evidence/stage8-formal/sift1m-15-thresholds.json"
BINARIES = ("vector_bench.exe", "vector_build.exe", "job_runner.exe")
EVIDENCE = ("registration.json", "run-config.json", "effective-config.json", "environment.json",
            "trace.jsonl", "queries.jsonl", "writes.jsonl", "receipts.jsonl", "samples.jsonl",
            "ground-truth.jsonl", "counters.json", "summary.json", "evaluation.json",
            "competition.json", "build-report.json", "latest-receipts.jsonl", "diskann-job.json",
            "convert-job.json", "online-job.json", "recover-job.json", "recover.log",
            "diagnostics.json")


@dataclass(frozen=True)
class Case:
    name: str
    dataset: str = "sift"
    percent: int = 15
    workers: int = 8
    rate: int = 10
    reads: int = 80
    backend: str = "windows_iocp"
    cache: str = "clock"
    prefetch: int = 4
    checkpoint: int = 96
    short: bool = False


def cases_for(args):
    if args.suite == "regression":
        return []
    if args.suite == "main":
        return [Case("pilot", short=True), Case("formal")]
    if args.suite == "memory":
        return [Case(f"sift-{workload}-{percent}", percent=percent, reads=reads)
                for percent in (10, 15, 20)
                for workload, reads in (("static", 100), ("mixed", 80))] + [
                    Case("sift-95-15", reads=95)]
    if args.suite == "capacity":
        return [Case(f"capacity-w{worker}-r{rate}", workers=worker, rate=rate)
                for worker in sorted(set(args.workers or (1, 8, 32, 64)))
                for rate in sorted(set(args.rate or (10, 20, 40, 80, 120)))]
    if args.suite == "ablation":
        return [
            Case("sync-direct", backend="synchronous", cache="disabled", prefetch=0),
            Case("sync-clock", backend="synchronous", prefetch=0),
            Case("iocp-clock", prefetch=0),
            *(Case(f"iocp-prefetch-{count}", prefetch=count) for count in (2, 4, 8)),
        ]
    if args.suite == "agent":
        return [Case(f"{agent}-{percent}", dataset=agent, percent=percent)
                for agent in ("oasst", "wildchat") for percent in (15, 10, 20)]
    return [Case(f"checkpoint-{count}", checkpoint=count, short=True) for count in (64, 96, 112)]


def write_json(path, data):
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temporary.replace(path)


def load_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def checked_output(argv, cwd):
    return subprocess.check_output(list(map(str, argv)), cwd=cwd, text=True,
                                   encoding="utf-8", errors="replace").strip()


def evidence(run):
    return {name: {"sha256": sha256(run / name), "bytes": (run / name).stat().st_size}
            for name in EVIDENCE if (run / name).is_file()}


def verdict(run, exit_code):
    if exit_code == 0:
        return "pass" if (run / "competition.json").is_file() else "incomplete"
    if not (run / "competition.json").is_file():
        return "incomplete"
    summary = load_json(run / "competition.json")
    if (summary.get("threshold_failures") and summary.get("recall_at_10", 0) is not None and
            summary["recall_at_10"] >= .85 and summary.get("recovery") and
            summary.get("evaluation_verdict", "pass") == "pass" and
            all(gate == "overlap_and_merges" for gate in summary.get("gate_failures", []))):
        return "performance_threshold_missed"
    return "acceptance_failed"


def capacity_boundaries(cases, runs):
    boundaries = {}
    for workers in sorted({case.workers for case in cases}):
        rows = []
        for case in (case for case in cases if case.workers == workers):
            results = [run["verdict"] for run in runs if run["case"] == case.name]
            status = "incomplete"
            if len(results) == 3:
                if all(result == "pass" for result in results):
                    status = "sustained"
                elif all(result in ("pass", "performance_threshold_missed") for result in results):
                    status = "performance_threshold_missed"
            rows.append({"rate": case.rate, "status": status})
        boundary = None
        for left, right in zip(rows, rows[1:]):
            if left["status"] == "sustained" and right["status"] == "performance_threshold_missed":
                boundary = [left["rate"], right["rate"]]
        if boundary and (any(row["status"] == "incomplete" for row in rows) or
                         any(row["status"] == "sustained" and row["rate"] > boundary[0]
                             for row in rows) or
                         any(row["status"] != "sustained" and row["rate"] < boundary[0]
                             for row in rows)):
            boundary = None
        boundaries[str(workers)] = {"adjacent_tested_rates": boundary, "rates": rows}
    return boundaries


def execute(args, cases):
    if sys.platform != "win32":
        raise ValueError("Run this suite on the Windows test machine")
    source, output = args.source.resolve(), args.output.resolve()
    if output.is_relative_to(source):
        raise ValueError("Use an output directory outside the source checkout")
    output.mkdir(parents=True, exist_ok=False)
    build = output / "build"
    checked = {}
    batch = {"suite": args.suite, "created_utc": utcnow(), "source": str(source),
             "steps": [], "runs": [], "status": "running"}
    report = output / "batch.json"

    def save():
        write_json(report, batch)

    def step(name, argv):
        argv = list(map(str, argv))
        log = output / f"{name}.log"
        entry = {"name": name, "argv": argv, "started_utc": utcnow(), "log": log.name}
        batch["steps"].append(entry)
        save()
        print(f"{name}  {log}", flush=True)
        with log.open("xb") as stream:
            code = subprocess.run(argv, cwd=source, stdin=subprocess.DEVNULL, stdout=stream,
                                  stderr=subprocess.STDOUT, check=False).returncode
        entry.update(exit_code=code, ended_utc=utcnow())
        save()
        return code

    def required_step(name, argv):
        if step(name, argv) != 0:
            raise ValueError(f"{name} failed, see {output / (name + '.log')}")

    try:
        commit = checked_output(["git", "rev-parse", "HEAD"], source)
        status = checked_output(["git", "status", "--porcelain"], source)
        batch.update(commit=commit, dirty=bool(status), source_status=status,
                     platform=platform.platform(), python=sys.version,
                     runner_sha256=sha256(Path(__file__)),
                     diagnostics_sha256=sha256(Path(__file__).with_name("performance_diagnostics.py")))
        if args.commit and commit != args.commit:
            raise ValueError(f"Expected {args.commit}, found {commit}")

        for case in cases:
            dataset = getattr(args, case.dataset)
            if dataset is None:
                raise ValueError(f"{case.name} needs --{case.dataset}")
            dataset = dataset.resolve()
            if args.suite in ("main", "diagnose"):
                registration = source / MAIN_REGISTRATION
            else:
                if args.registrations is None:
                    raise ValueError("Supply --registrations for the selected formal cases")
                registration = args.registrations / f"{case.name}.json"
            manifest = dataset / "dataset.json"
            expected_group = {"sift": "sift1m", "oasst": "agent", "wildchat": "agent-wildchat"}
            if load_json(manifest)["group"] != expected_group[case.dataset]:
                raise ValueError(f"{case.name} received a dataset from the wrong group")
            copy = output / "registrations" / f"{case.name}.json"
            copy.parent.mkdir(exist_ok=True)
            shutil.copyfile(registration, copy)
            checked[case.name] = (dataset, copy)
        batch["inputs"] = {name: {"dataset": str(dataset),
                                  "dataset_sha256": sha256(dataset / "dataset.json"),
                                  "thresholds_sha256": sha256(registration)}
                           for name, (dataset, registration) in checked.items()}

        if args.boost is None or (args.suite != "regression" and args.diskann is None):
            raise ValueError("Supply --boost and, for measurement suites, --diskann")
        if args.agent_python and not args.agent_python.is_file():
            raise ValueError("The supplied --agent-python executable is missing")
        batch["langchain_test_python"] = str(args.agent_python.resolve()) if args.agent_python else None
        probe = ("$ErrorActionPreference='Stop'; "
                 "Get-CimInstance Win32_OperatingSystem | Format-List Caption,Version,BuildNumber,TotalVisibleMemorySize; "
                 "Get-CimInstance Win32_Processor | Format-List Name,NumberOfLogicalProcessors; "
                 "Get-CimInstance Win32_LogicalDisk | Format-Table DeviceID,FileSystem,FreeSpace,Size; "
                 "Get-PhysicalDisk | Format-Table FriendlyName,BusType,MediaType,Size")
        if args.diskann:
            batch["diskann_sha256"] = sha256(args.diskann)
        batch["tool_versions"] = {"cmake": checked_output([args.cmake, "--version"], source)}
        step("hardware", ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", probe])
        required_step("configure", [args.cmake, "-S", source, "-B", build,
                      "-G", "Visual Studio 17 2022", "-A", "x64",
                      f"-DAGENT_IO_BOOST_INCLUDE={args.boost.resolve()}",
                      f"-DAGENT_IO_TEST_PYTHON={sys.executable}",
                      f"-DAGENT_IO_AGENT_TEST_PYTHON={args.agent_python.resolve() if args.agent_python else ''}"])
        configurations = ("Release",) if args.suite == "diagnose" else ("Debug", "Release")
        for config in configurations:
            required_step(f"build-{config}", [args.cmake, "--build", build, "--config", config])
            if args.suite != "diagnose":
                required_step(f"ctest-{config}", [args.ctest, "--test-dir", build, "-C", config,
                                                  "--output-on-failure", "--no-tests=error"])
        binaries = build / "Release"
        batch["binaries_sha256"] = {name: sha256(binaries / name) for name in BINARIES}
        save()

        for case in cases:
            dataset, registration = checked[case.name]
            duration = 240000 if case.short else 300000 if case.reads == 100 else 1800000
            warmup = 60000 if case.reads == 100 else 0
            for repeat in range(1, 2 if case.short else 4):
                name = f"{case.name}-{repeat:03}"
                run = output / name
                entry = {"case": case.name, "repeat": repeat, "directory": name,
                         "verdict": "incomplete"}
                batch["runs"].append(entry)
                command = [sys.executable, source / "tools/benchmark/run-competition.py",
                           "--run", run, "--run-id", name, "--dataset", dataset,
                           "--binaries", binaries, "--diskann", args.diskann.resolve(),
                           "--percent", case.percent, "--workers", case.workers, "--rate", case.rate,
                           "--read-percent", case.reads, "--duration-ms", duration, "--warmup-ms", warmup,
                           "--seed", 20261128, "--backend", case.backend, "--cache", case.cache,
                           "--prefetch", case.prefetch, "--candidates", 64, "--fixed-checkpoint",
                           "--checkpoint-rows", case.checkpoint, "--segment-budget", 4,
                           "--build-mib", 4096, "--build-threads", 6, "--registration", registration]
                if not case.short:
                    command.append("--formal")
                code = step(name, command)
                entry["exit_code"] = code
                entry["verdict"] = verdict(run, code)
                if run.is_dir():
                    step(f"{name}-diagnostics",
                         [sys.executable, Path(__file__).with_name("performance_diagnostics.py"),
                          "--run", run, "--output", run / "diagnostics.json"])
                    entry["evidence"] = evidence(run)
                save()
                if args.suite == "main" and entry["verdict"] != "pass":
                    raise ValueError(f"{name} missed a gate or did not finish")
        if args.suite == "capacity":
            boundaries = capacity_boundaries(cases, batch["runs"])
            batch["capacity_boundaries"] = boundaries
            passed = all(row["adjacent_tested_rates"] for row in boundaries.values())
        else:
            passed = all(entry["verdict"] == "pass" for entry in batch["runs"])
        batch["status"] = "pass" if passed else "review"
        return 0 if passed else 1
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, KeyboardInterrupt) as error:
        batch.update(status="interrupted" if isinstance(error, KeyboardInterrupt) else "failed",
                     error=str(error))
        print(f"{type(error).__name__}  {error}", file=sys.stderr)
        return 130 if isinstance(error, KeyboardInterrupt) else 1
    finally:
        batch["ended_utc"] = utcnow()
        save()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--suite", default="main",
                        choices=("regression", "main", "memory", "capacity", "ablation", "agent", "diagnose"))
    parser.add_argument("--list-cases", action="store_true")
    parser.add_argument("--case", action="append")
    parser.add_argument("--workers", type=int, action="append")
    parser.add_argument("--rate", type=int, action="append")
    parser.add_argument("--source", type=Path, default=ROOT)
    parser.add_argument("--commit", help="Require this full source commit before running")
    parser.add_argument("--output", type=Path)
    for path in ("boost", "diskann", "sift", "oasst", "wildchat", "agent-python", "registrations"):
        parser.add_argument(f"--{path}", type=Path)
    parser.add_argument("--cmake", default="cmake")
    parser.add_argument("--ctest", default="ctest")
    args = parser.parse_args()
    if any(value <= 0 for value in (args.workers or []) + (args.rate or [])):
        parser.error("Worker counts and rates must be positive")
    cases = cases_for(args)
    if args.case:
        if set(args.case) - {row.name for row in cases}:
            parser.error("Select cases from the current suite")
        cases = [row for row in cases if row.name in args.case]
    if args.list_cases:
        for case in cases:
            print(case.name)
        return 0
    if args.output is None:
        parser.error("--output is required unless listing cases")
    try:
        return execute(args, cases)
    except (OSError, ValueError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    sys.exit(main())
