"""Batch 1216 only: version the aggregate CSV without changing the registered driver."""
from pathlib import Path
import shutil
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "tools/benchmark"))
import phase1

original_table = phase1.table


def snapshot(path, rows):
    dest = path.with_name(f"summary-{len(rows):02}.csv")
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        result = Path(tmp) / dest.name
        original_table(result, rows)
        if dest.exists():
            phase1.require(dest.read_bytes() == result.read_bytes(), "inconsistent summary")
        else:
            result.rename(dest)


if __name__ == "__main__":
    batch = Path(sys.argv[2]).resolve()
    phase1.require(sys.argv[1] == "run" and phase1.digest(batch / "registration.json") ==
                   "9818020ec951110b98127aabed4492b3d994fee052c71dd6c42a52ec330734c8",
                   "wrong registration")
    record = batch / "meta/resume.py"
    if not record.exists():
        shutil.copyfile(__file__, record)
    phase1.require(phase1.digest(record) == phase1.digest(Path(__file__)), "resume changed")
    phase1.table = snapshot
    phase1.main()
