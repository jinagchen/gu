"""Content digest over the source tree the measurements were taken from.

The repository ships without ``.git``, so a commit id is not available. The
stage 8 report therefore identifies the code by a digest over file paths and
file contents. This script is the recipe: run it from the repository root and
compare the printed value with ``docs/stage8-b-completion.md``.

The digest is order-stable (paths sorted by their POSIX form), independent of
checkout location and line endings (bytes are hashed, not decoded), and skips
``__pycache__`` so that running the scripts cannot change the identity it is
supposed to describe.

    python tools/evaluation/stage8-source-digest.py [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOTS = ("src", "include", "tools", "tests", "evaluation")
IGNORED_DIRECTORIES = {"__pycache__"}
ROOT = Path(__file__).resolve().parents[2]


def files() -> list[Path]:
    found: list[Path] = []
    for name in ROOTS:
        base = ROOT / name
        if not base.is_dir():
            raise SystemExit(f"missing source tree: {base}")
        for path in base.rglob("*"):
            if not path.is_file():
                continue
            if IGNORED_DIRECTORIES.intersection(path.relative_to(ROOT).parts):
                continue
            found.append(path)
    return sorted(found, key=lambda item: item.relative_to(ROOT).as_posix())


def digest() -> tuple[str, int]:
    accumulator = hashlib.sha256()
    paths = files()
    for path in paths:
        relative = path.relative_to(ROOT).as_posix()
        content = hashlib.sha256(path.read_bytes()).hexdigest()
        accumulator.update(relative.encode("utf-8") + b"\n")
        accumulator.update(content.encode("ascii") + b"\n")
    return accumulator.hexdigest(), len(paths)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--json", action="store_true", help="machine-readable output")
    args = parser.parse_args(argv)

    value, count = digest()
    if args.json:
        print(json.dumps({"sha256": value, "files": count, "roots": list(ROOTS)},
                         ensure_ascii=False))
    else:
        print(f"{value}  {count} files  ({', '.join(ROOTS)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
