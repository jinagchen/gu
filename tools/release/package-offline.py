"""Stage a source and runnable RecallFlow package from existing offline inputs."""

import argparse
from email.parser import BytesParser
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[2]


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def key(name):
    return re.sub(r"[-_.]+", "-", name).lower()


def read_wheel(path):
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        wheel_name = next((item for item in names if item.endswith(".dist-info/WHEEL")), None)
        if not wheel_name:
            return None
        prefix = wheel_name.removesuffix("WHEEL")
        wheel = BytesParser().parsebytes(archive.read(wheel_name))
        metadata = BytesParser().parsebytes(archive.read(prefix + "METADATA"))
        # A cached response uses an opaque filename. The dist-info directory
        # and wheel's embedded compatibility tag recover its wheel filename.
        stem = prefix.removesuffix(".dist-info/")
        build = wheel.get("Build")
        for tag in wheel.get_all("Tag", []):
            python, abi, platform = tag.split("-")
            if platform not in ("win_amd64", "any") or python not in (
                    "cp312", "cp311", "cp310", "cp39", "cp38", "py3"):
                continue
            if python not in ("cp312", "py3") and abi != "abi3":
                continue
            name = "-".join(part for part in (stem, build, tag) if part) + ".whl"
            license_files = sorted(item for item in names if item.startswith(prefix) and
                                   not item.endswith("/") and
                                   ("license" in item.lower() or "notice" in item.lower()))
            result = {"name": metadata["Name"], "version": metadata["Version"], "wheel": name,
                      "tag": tag, "license_expression": metadata.get("License-Expression"),
                      "license": metadata.get("License"), "license_files": license_files,
                      "license_classifiers": [item for item in metadata.get_all("Classifier", [])
                                              if item.startswith("License ::")]}
            return result
    return None


def wheelhouse(source, package, include_evaluation):
    locks = [package / "tools/agent/requirements.txt"]
    if include_evaluation:
        locks.append(package / "evaluation/requirements.lock.txt")
    # The build and demo have separate environments. Keep both wheel versions
    # when the two locks intentionally select different versions.
    targets = {(key(name), version) for lock in locks
               for name, version in (line.split("==") for line in lock.read_text().splitlines() if line)}
    selected = {}
    for path in sorted(source.rglob("*")):
        if path.suffix not in (".whl", ".body") or not zipfile.is_zipfile(path):
            continue
        metadata = read_wheel(path)
        if metadata:
            target = key(metadata["name"]), metadata["version"]
            if target in targets and target not in selected:
                selected[target] = path, metadata
    if targets != selected.keys():
        missing = sorted(targets - selected.keys())
        raise ValueError("Missing pinned offline wheels: " + ", ".join("==".join(item) for item in missing))
    (package / "wheelhouse").mkdir()
    result = []
    for _, (path, metadata) in sorted(selected.items()):
        destination = package / "wheelhouse" / metadata["wheel"]
        shutil.copyfile(path, destination)
        metadata["sha256"] = digest(destination)
        with zipfile.ZipFile(path) as archive:
            for license_file in metadata["license_files"]:
                location = package / "licenses" / "python" / metadata["wheel"] / Path(license_file).name
                location.parent.mkdir(parents=True, exist_ok=True)
                location.write_bytes(archive.read(license_file))
        result.append(metadata)
    return result


def package_tree(args):
    out = args.output.resolve()
    out.mkdir(parents=True)
    tracked = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT)
    for name in sorted(set(tracked.decode("utf-8").split("\0")) - {""}):
        source = ROOT / name
        if not source.is_file() or source.is_symlink() or source.match("*.pyc"):
            continue
        target = out / name
        target.parent.mkdir(parents=True, exist_ok=True)
        # Preserve binaries. Text in the package follows the repository's LF
        # rule, including the hash-bound EVAL fixture.
        if source.suffix in {".md", ".cpp", ".hpp", ".ps1", ".py", ".json", ".jsonl", ".txt"}:
            target.write_bytes(source.read_bytes().replace(b"\r\n", b"\n"))
        else:
            shutil.copyfile(source, target)
    (out / "bin").mkdir()
    for binary in ("vector_build", "vector_tool", "vector_service", "vector_bench", "job_runner"):
        shutil.copyfile(args.binaries / (binary + ".exe"), out / "bin" / (binary + ".exe"))
    shutil.copytree(args.boost, out / "vendor" / "boost", ignore=shutil.ignore_patterns("*.obj", "*.pdb"))
    boost_license = next(iter(args.boost.rglob("LICENSE_1_0.txt")),
                         ROOT / "tools/release/licenses/Boost-LICENSE_1_0.txt")
    (out / "licenses").mkdir(exist_ok=True)
    shutil.copyfile(boost_license, out / "licenses" / "Boost-LICENSE_1_0.txt")
    inventory = wheelhouse(args.wheel_cache, out, args.include_evaluation_wheels)
    (out / "licenses" / "python-inventory.json").write_text(
        json.dumps(inventory, indent=2) + "\n", encoding="utf-8")
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True, cwd=ROOT).strip()
    dirty = bool(subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT))
    manifest = {"schema_version": 1, "base_commit": head, "working_tree_dirty": dirty,
                "evaluation_wheels_included": args.include_evaluation_wheels,
                "python_version": sys.version.split()[0], "boost": "1.78.0",
                "files": {file.relative_to(out).as_posix(): digest(file)
                          for file in sorted(out.rglob("*")) if file.is_file()}}
    (out / "package-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Staged {len(manifest['files'])} files under {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--binaries", required=True, type=Path)
    parser.add_argument("--boost", required=True, type=Path,
                        help="Boost 1.78 include directory (parent of boost/)")
    parser.add_argument("--wheel-cache", required=True, type=Path)
    parser.add_argument("--include-evaluation-wheels", action="store_true",
                        help="Also require the optional full evaluation wheel set")
    args = parser.parse_args()
    if args.output.exists():
        parser.error("output must be a new directory")
    try:
        package_tree(args)
    except (OSError, ValueError, zipfile.BadZipFile) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
