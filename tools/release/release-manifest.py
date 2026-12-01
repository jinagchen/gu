"""Freeze, verify and package the release tree without relying on git.

The team's CI checkout has history, but a submission is judged from an
extracted directory: no ``.git``, no build tree, no run outputs. This script
defines the shipped set, digests it, and can re-check or archive it later.

    python tools/release/release-manifest.py --write docs/evidence/stage9-b/release-manifest.json
    python tools/release/release-manifest.py --check docs/evidence/stage9-b/release-manifest.json
    python tools/release/release-manifest.py --stage D:/agent-io-stage9/clean/src
    python tools/release/release-manifest.py --zip D:/agent-io-release/recallflow-1.0.0-rc1.zip

``--check`` exits 1 on any drift, so a frozen tree can be proven frozen
without trusting commit metadata. ``--stage`` copies exactly the shipped set
into a new directory, which is how the clean-room build gets its input; a
staged tree that builds and passes the tests is the closest local analogue of
an extracted submission.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# Directories that are build output, local state or third-party scratch. They
# are excluded by .gitignore as well; keeping the list here means the released
# set is defined by the script, not by whichever ignore file happens to sit in
# the extraction directory.
#
# Output directories are matched only at the repository root. Matching the name
# anywhere dropped ``tools/build/`` — the source of ``vector_build`` — and the
# staged tree then failed to configure. Cache directories are matched at any
# depth because they appear next to each script that was executed.
EXCLUDED_ROOT_DIRECTORIES = {".git", ".vs", ".venv", "build", "out", "data", "runs"}
EXCLUDED_ANY_DIRECTORIES = {"__pycache__", ".mypy_cache", ".pytest_cache", "node_modules"}
EXCLUDED_SUFFIXES = {".pyc", ".pyo", ".obj", ".pdb", ".ilk", ".exe", ".dll", ".lib"}
SCHEMA_VERSION = 1
# The manifest cannot contain its own digest, and an archive cannot contain the
# manifest that describes it: verifying the extracted archive would report one
# extra file. The path is skipped for every operation, so writing, zipping,
# staging and checking all see the same set.
SELF_PATH = "docs/evidence/stage9-b/release-manifest.json"


def version() -> str:
    path = ROOT / "VERSION"
    if not path.is_file():
        raise SystemExit("VERSION is missing at the repository root")
    return path.read_text(encoding="utf-8").strip()


def shipped_files(ignore: Path | None = None, root: Path | None = None) -> list[Path]:
    base = root or ROOT
    found: list[Path] = []
    skip = ignore.resolve() if ignore else None
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        relative = path.relative_to(base)
        parts = relative.parts
        if parts and parts[0] in EXCLUDED_ROOT_DIRECTORIES:
            continue
        if EXCLUDED_ANY_DIRECTORIES.intersection(parts):
            continue
        if path.suffix.lower() in EXCLUDED_SUFFIXES:
            continue
        # A manifest cannot contain its own digest; leave it out on both sides
        # so that writing and checking the same path stay symmetric.
        if relative.as_posix() == SELF_PATH:
            continue
        if skip is not None and path.resolve() == skip:
            continue
        found.append(path)
    return sorted(found, key=lambda item: item.relative_to(base).as_posix())


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def tree_digest(entries: dict[str, dict[str, object]]) -> str:
    accumulator = hashlib.sha256()
    for name in sorted(entries):
        accumulator.update(name.encode("utf-8") + b"\0")
        accumulator.update(str(entries[name]["sha256"]).encode("ascii") + b"\n")
    return accumulator.hexdigest()


def build_manifest(ignore: Path | None = None) -> dict[str, object]:
    entries = {}
    for path in shipped_files(ignore):
        relative = path.relative_to(ROOT).as_posix()
        entries[relative] = {"sha256": digest(path), "bytes": path.stat().st_size}
    return {
        "schema_version": SCHEMA_VERSION,
        "version": version(),
        "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "roots": "repository root, excluding build output and local state",
        "file_count": len(entries),
        "digest_sha256": tree_digest(entries),
        "files": entries,
    }


def write_manifest(target: Path) -> int:
    manifest = build_manifest(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
                      encoding="utf-8")
    print(f"{manifest['version']}  {manifest['digest_sha256']}  "
          f"{manifest['file_count']} files -> {target}")
    return 0


def check_manifest(target: Path) -> int:
    frozen = json.loads(target.read_text(encoding="utf-8"))
    if frozen.get("schema_version") != SCHEMA_VERSION:
        print(f"manifest schema {frozen.get('schema_version')} is not {SCHEMA_VERSION}")
        return 1
    expected = frozen["files"]
    actual = {}
    for path in shipped_files(target):
        relative = path.relative_to(ROOT).as_posix()
        actual[relative] = {"sha256": digest(path), "bytes": path.stat().st_size}
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(name for name in set(expected) & set(actual)
                     if expected[name]["sha256"] != actual[name]["sha256"])
    frozen_version = frozen.get("version")
    current_version = version()
    print(f"frozen {frozen_version} / {frozen['digest_sha256']} / {len(expected)} files")
    print(f"tree   {current_version} / {tree_digest(actual)} / {len(actual)} files")
    for label, items in (("missing", missing), ("added", extra), ("changed", changed)):
        if items:
            print(f"{label} ({len(items)}):")
            for name in items[:20]:
                print(f"  {name}")
            if len(items) > 20:
                print(f"  ... {len(items) - 20} more")
    if missing or extra or changed or frozen_version != current_version:
        print("drift detected")
        return 1
    print("no drift")
    return 0


def stage_tree(target: Path) -> int:
    """Copy exactly the shipped set into a new directory.

    Bytes are copied verbatim: the release is defined by content digests, so a
    staging step that rewrote line endings would produce a tree that no longer
    matches its own manifest.
    """
    if target.exists() and any(target.iterdir()):
        print(f"{target} is not empty; staging refuses to mix trees")
        return 1
    target.mkdir(parents=True, exist_ok=True)
    count = 0
    total = 0
    for path in shipped_files():
        destination = target / path.relative_to(ROOT)
        destination.parent.mkdir(parents=True, exist_ok=True)
        data = path.read_bytes()
        destination.write_bytes(data)
        count += 1
        total += len(data)
    print(f"staged {count} files / {total} bytes -> {target}")
    return 0


def verify_directory(target: Path, manifest_path: Path) -> int:
    """Compare an extracted or staged directory with a frozen manifest."""
    frozen = json.loads(manifest_path.read_text(encoding="utf-8"))
    expected = frozen["files"]
    actual = {}
    for path in shipped_files(manifest_path, root=target):
        relative = path.relative_to(target).as_posix()
        actual[relative] = {"sha256": digest(path), "bytes": path.stat().st_size}
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    changed = sorted(name for name in set(expected) & set(actual)
                     if expected[name]["sha256"] != actual[name]["sha256"])
    print(f"manifest {frozen.get('version')} / {len(expected)} files")
    print(f"package  {target} / {len(actual)} files")
    for label, items in (("missing", missing), ("added", extra), ("changed", changed)):
        if items:
            print(f"{label} ({len(items)}):")
            for name in items[:20]:
                print(f"  {name}")
            if len(items) > 20:
                print(f"  ... {len(items) - 20} more")
    if missing or extra or changed:
        print("package does not match the manifest")
        return 1
    print("package matches the manifest")
    return 0


def write_zip(target: Path) -> int:
    manifest = build_manifest(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    # Deterministic archive: sorted entries and a fixed timestamp so two runs on
    # the same tree produce byte-identical bytes for the same zlib level.
    stamp = (1980, 1, 1, 0, 0, 0)
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for name in sorted(manifest["files"]):
            info = zipfile.ZipInfo(name, date_time=stamp)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, (ROOT / name).read_bytes())
    print(f"{manifest['version']}  {manifest['file_count']} files  "
          f"{target.stat().st_size} bytes -> {target}")
    print(f"tree digest {manifest['digest_sha256']}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--write", type=Path, metavar="MANIFEST",
                       help="write a manifest for the current tree")
    group.add_argument("--check", type=Path, metavar="MANIFEST",
                       help="compare the tree with a frozen manifest")
    group.add_argument("--zip", type=Path, metavar="ARCHIVE",
                       help="write a deterministic source archive")
    group.add_argument("--stage", type=Path, metavar="DIRECTORY",
                       help="copy the shipped set into a new directory")
    group.add_argument("--verify-dir", type=Path, metavar="DIRECTORY",
                       help="compare a staged or extracted directory with --manifest")
    parser.add_argument("--manifest", type=Path, metavar="MANIFEST",
                        help="frozen manifest for --verify-dir")
    args = parser.parse_args(argv)
    if args.write:
        return write_manifest(args.write)
    if args.check:
        return check_manifest(args.check)
    if args.stage:
        return stage_tree(args.stage)
    if args.verify_dir:
        if not args.manifest:
            parser.error("--verify-dir needs --manifest")
        return verify_directory(args.verify_dir, args.manifest)
    return write_zip(args.zip)


if __name__ == "__main__":
    sys.exit(main())
