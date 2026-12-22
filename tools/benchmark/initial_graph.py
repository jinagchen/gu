"""Seal only at the converter/online boundary; never import a used run as a seed."""

import hashlib
import json
from pathlib import Path
import shutil
import stat
from uuid import UUID


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def inventory(root):
    files = {}
    for path in [root, *root.rglob("*")]:
        info = path.lstat()
        require(not (getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)
                and not path.is_symlink(), f"linked graph path: {path}")
        if path.is_dir():
            continue
        require(info.st_nlink == 1, f"hard-linked graph file: {path}")
        files[path.relative_to(root).as_posix()] = dict(bytes=info.st_size, sha256=digest(path))
    return files


def inspect_index(root, build, report):
    files = inventory(root)
    current = read(root / "CURRENT")
    manifest = "manifests/manifest-1.json"
    require(current["manifest"] == manifest and current["sha256"] == files[manifest]["sha256"],
            "unexpected CURRENT generation or digest")
    m = read(root / manifest)
    data = build["dataset"]
    count = data["vector_count"]
    require(str(UUID(current["instance_id"])) == m["instance_id"] and
            int(m["generation"]) == 1 and int(m["checkpoint_sequence"]) == 0 and
            int(m["wal_replay_after"]) == 0 and m["live_count"] == count and
            m["dimension"] == data["dimension"] and len(m["segments"]) == 1,
            "instance, generation, geometry or history mismatch")
    s = m["segments"][0]
    base = "segments/" + str(UUID(s["uuid"]))
    meta = base + "/segment.json"
    require(set(files) == {"CURRENT", manifest, meta, base + "/graph.bin", base + "/versions.bin"}
            and not (root / "wal").exists(), "unexpected index files or WAL history")
    require(s["kind"] == "base" and int(s["generation"]) == 1 and int(s["covered_sequence"]) == 0
            and s["node_count"] == count and s["metadata"]["path"] == meta
            and files[meta]["sha256"] == s["metadata"]["sha256"]
            and files[meta]["bytes"] == int(s["metadata"]["physical_bytes"]),
            "invalid base metadata")
    segment = read(root / meta)
    directory = segment["version_directory"]
    require(segment["segment_uuid"] == s["uuid"] and segment["node_count"] == count
            and segment["layout"] == m["layout"] and segment["dimension"] == data["dimension"]
            and m["layout"]["max_degree"] == build["native"]["max_degree"]
            and segment["block_bytes"] == m["block_bytes"]
            and directory["entry_count"] == count and directory["file"] == "versions.bin"
            and directory["record_bytes"] == 32, "inconsistent segment layout")
    require(report["published"] and report["build_id"] == build["build_id"]
            and report["node_count"] == count and report["graph_sha256"] == s["content_sha256"]
            and int(report["file_bytes"]) == int(s["file_bytes"]) ==
            int(count) * m["layout"]["row_bytes"], "builder evidence mismatch")
    require(sorted(f["path"] for f in segment["files"]) == ["graph.bin", "versions.bin"],
            "invalid segment file list")
    for f in segment["files"]:
        item = files[base + "/" + f["path"]]
        name = Path(f["path"]).stem
        require(item["sha256"] == f["sha256"] == report[name + "_sha256"]
                and item["bytes"] == int(f["physical_bytes"])
                and int(f["logical_bytes"]) == int(count) *
                (32 if name == "versions" else m["layout"]["row_bytes"]), f"bad {name}")
    return dict(instance=m["instance_id"], index=files)


def identity(run, args):
    build = read(run / "build.json")
    report = read(run / "build-report.json")
    require(not any((run / name).exists() for name in
                    ("online.log", "online-job.json", "writes.jsonl", "receipts.jsonl", "recover.log")),
            "seed has online history")
    evidence = {}
    for name in ("inputs/base.f32", "inputs/base.ids.u64", "vamana_disk.index",
                 "build.json", "build-report.json", "convert-job.json", "diskann-job.json"):
        path = run / name
        evidence[name] = dict(bytes=path.stat().st_size, sha256=digest(path))
    for name, key in (("inputs/base.f32", "vectors"), ("inputs/base.ids.u64", "ids")):
        require(evidence[name]["sha256"] == build["dataset"]["sha256"][key], "seed input mismatch")
    require(evidence["vamana_disk.index"]["sha256"] == report["source_diskann_sha256"],
            "raw graph mismatch")
    return dict(build_id=build["build_id"], evidence=evidence, diskann=digest(args.diskann),
                converter=digest(getattr(args, "seed_converter", None) or args.binaries / "vector_build.exe"),
                search_gb=args.diskann_search_gb, build_gb=args.diskann_build_gb,
                **inspect_index(run / "index", build, report))


def seal(args):
    run = args.run
    record = identity(run, args)
    with (run / "seed.json").open("x") as stream:
        json.dump(record, stream, indent=2)
    for path in run.rglob("*"):
        if path.is_file():
            path.chmod(stat.S_IREAD)


def verify(args):
    seed = args.reuse_seed
    require(digest(seed / "seed.json") == args.seed_sha256, "wrong seed fingerprint")
    record = read(seed / "seed.json")
    require(identity(seed, args) == record, "seed changed")
    return record


def clone(args):
    seed, run = args.reuse_seed, args.run
    record = verify(args)
    build = read(run / "build.json")
    require(args.run_id != record["build_id"], "run_id reuses build_id")
    build["build_id"] = record["build_id"]
    require(build == read(seed / "build.json"), "wrong build parameters or inputs")
    shutil.copyfile(seed / "build.json", run / "build.json")
    shutil.copyfile(seed / "build-report.json", run / "build-report.json")
    config = read(run / "run-config.json")
    config["index"]["build_id"] = record["build_id"]
    (run / "run-config.json").write_text(json.dumps(config, separators=(",", ":")), encoding="utf-8")
    shutil.copytree(seed / "index", run / "index", copy_function=shutil.copyfile)
    require(inventory(run / "index") == record["index"], "copy verification failed")
    for name in record["index"]:
        require(not (run / "index" / name).samefile(seed / "index" / name), "shared file")
    (run / "seed-copy.json").write_text(json.dumps(dict(
        source=str(seed), sha256=args.seed_sha256, **record), indent=2), encoding="utf-8")
