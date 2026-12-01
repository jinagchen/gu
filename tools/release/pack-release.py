"""Assemble a runnable release directory from the frozen source set.

``release-manifest.py`` defines and digests the shipped sources. This script
turns that set into the directory a reviewer can actually use: sources,
prebuilt binaries and the licence files, under one manifest.

The binaries are linked against the Boost headers only at build time
(``BOOST_ALL_NO_LIB`` / ``BOOST_JSON_NO_LIB``), so the package runs without a
Boost installation; rebuilding ``vector_bench`` or ``vector_service`` needs the
pinned 1.78.0 headers described in ``README.md``.

    python tools/release/pack-release.py --output D:/agent-io-release/recallflow-1.0.0-rc1 \\
        --binaries build/stage9-clean/src3/build/release

The output directory must be new: a package that can be rewritten silently is
not evidence of what was shipped.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
BINARIES = ("vector_build", "vector_bench", "vector_tool", "vector_service", "job_runner")
SCHEMA_VERSION = 1


def manifest_module():
    """Load release-manifest.py by path: the name is not importable."""
    spec = importlib.util.spec_from_file_location("release_manifest", HERE / "release-manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def tree_digest(entries: dict[str, str]) -> str:
    accumulator = hashlib.sha256()
    for name in sorted(entries):
        accumulator.update(name.encode("utf-8") + b"\0")
        accumulator.update(entries[name].encode("ascii") + b"\n")
    return accumulator.hexdigest()


def pack(output: Path, binaries: Path, manifest) -> int:
    if output.exists() and any(output.iterdir()):
        raise SystemExit(f"{output} is not empty; the package must be new")
    missing = [name for name in BINARIES if not (binaries / (name + ".exe")).is_file()]
    if missing:
        raise SystemExit("missing binaries: " + ", ".join(missing))

    sources = manifest.shipped_files()
    for path in sources:
        destination = output / path.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(path.read_bytes())
    for name in BINARIES:
        (output / "bin").mkdir(exist_ok=True)
        shutil.copyfile(binaries / (name + ".exe"), output / "bin" / (name + ".exe"))
    boost_license = HERE / "licenses" / "Boost-LICENSE_1_0.txt"
    if boost_license.is_file():
        (output / "licenses").mkdir(exist_ok=True)
        shutil.copyfile(boost_license, output / "licenses" / "Boost-LICENSE_1_0.txt")

    entries = {}
    for path in sorted(output.rglob("*")):
        if path.is_file():
            entries[path.relative_to(output).as_posix()] = digest(path)
    package = {
        "schema_version": SCHEMA_VERSION,
        "version": manifest.version(),
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source_manifest": "docs/evidence/stage9-b/release-manifest.json",
        "binaries": [f"bin/{name}.exe" for name in BINARIES],
        "file_count": len(entries),
        "total_bytes": sum((output / name).stat().st_size for name in entries),
        "digest_sha256": tree_digest(entries),
        "files": entries,
    }
    (output / "package-manifest.json").write_text(
        json.dumps(package, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"{package['version']}  {package['digest_sha256']}  {package['file_count']} files  "
          f"{package['total_bytes']} bytes -> {output}")
    return 0


def verify(package: Path) -> int:
    """Re-hash a package against its own manifest."""
    manifest = json.loads((package / "package-manifest.json").read_text(encoding="utf-8"))
    expected = manifest["files"]
    actual = {path.relative_to(package).as_posix(): digest(path)
              for path in sorted(package.rglob("*")) if path.is_file()}
    actual.pop("package-manifest.json", None)
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(name for name in set(expected) & set(actual)
                     if expected[name] != actual[name])
    print(f"manifest {manifest.get('version')} / {len(expected)} files / "
          f"{manifest.get('digest_sha256')}")
    for label, items in (("missing", missing), ("added", extra), ("changed", changed)):
        if items:
            print(f"{label} ({len(items)}): " + ", ".join(items[:10]))
    if missing or extra or changed:
        print("package does not match its manifest")
        return 1
    print("package matches its manifest")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="new directory to assemble")
    parser.add_argument("--binaries", type=Path,
                        help="directory holding the Release executables")
    parser.add_argument("--verify", type=Path, metavar="PACKAGE",
                        help="re-hash an assembled package against its manifest")
    args = parser.parse_args(argv)
    if args.verify:
        return verify(args.verify.resolve())
    if not args.output or not args.binaries:
        parser.error("--output and --binaries are required unless --verify is used")
    return pack(args.output.resolve(), args.binaries.resolve(), manifest_module())


if __name__ == "__main__":
    sys.exit(main())
