"""Only for an isolated failure reviewed in the 1216 batch; never changes a verdict."""
from pathlib import Path
import sys
from types import SimpleNamespace
from resume import phase1


def independent(batch, name, review):
    """Launch one already registered, isolated case after a documented stop review."""
    path = batch / "registration.json"
    reg = phase1.read(path)
    prior = {"c14": "c16", "d8": "c14", "e14": "d8", "e16": "d8"}[name]
    previous = batch / "evidence" / prior
    phase1.require(phase1.digest(path) ==
                   "9818020ec951110b98127aabed4492b3d994fee052c71dd6c42a52ec330734c8",
                   "wrong batch")
    run = batch / "runs" / prior
    summary = phase1.read(previous / "summary.json")
    verdict = phase1.read(run / "evaluation.json")
    counters = phase1.read(run / "counters.json")
    phase1.require(verdict["verdict"] == "pass" and not verdict["writes"]["uncertain"]
                   and not counters["run_incomplete"] and not counters["requires_review"]
                   and not int(counters["engine_counters"]["io_read_errors"]),
                   "cannot isolate previous failure")
    if prior != "d8":
        phase1.require(summary["uncertain"] == summary["missing"] == 0 and
                       summary["continued"] == summary["acks"]+1 and
                       all(r["error"]["message"] == "Client queue is full"
                           for r in phase1.read(previous / "issues.json")["failures"]),
                       "not a pure queue failure")
    note = phase1.read(review)
    phase1.require(note["prior"] == prior and note["next"] == name and note["reason"]
                   and note["previous_hashes"] == phase1.digest(previous / "hashes.json")
                   and note["registration"] == phase1.digest(path), "review does not match evidence")
    phase1.require(not (batch / "runs" / name).exists() and
                   not (batch / "evidence" / name).exists(), "existing case")
    if name == "c14":
        phase1.require(phase1.read(batch / "evidence/b14/summary.json")["clean"], "B14 failed")
    cmd = reg["commands"][name]
    args = SimpleNamespace(batch=batch, dataset=Path(cmd[cmd.index("--dataset")+1]),
                           diskann=Path(cmd[cmd.index("--diskann")+1]))
    phase1.require(phase1.freeze(args) == reg["candidate"], "candidate mismatch")
    phase1.require(cmd == phase1.command(args, name, int(name[1:]), 1800,
                   "detail" if name.startswith("e") else "events", path), "command mismatch")
    phase1.execute(batch, name, cmd)
    run, out = batch / "runs" / name, batch / "evidence" / name
    summary = phase1.run_audit(run, out)
    phase1.dump(out / "hashes.json", {p.relative_to(run).as_posix(): phase1.digest(p)
                                     for p in run.rglob("*") if p.is_file()})
    print(summary, flush=True)
    return int(summary["long"] != "pass")


if __name__ == "__main__":
    root = Path(sys.argv[1]).resolve()
    case = sys.argv[2]
    sys.exit(independent(root, case, root / f"meta/review-before-{case}.json"))
