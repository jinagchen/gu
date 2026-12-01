"""Convert locally staged competition data to the benchmark's raw format."""

import argparse
import gzip
import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from evaluation import check, static_fixture as fx

OASST_REVISION = "fdf72ae0827c1cda404aff25b6603abec9e3399b"
BGE_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
FILES = {"vectors": "base.f32", "ids": "base.ids.u64", "queries": "queries.f32",
         "query_ids": "query.ids.u64", "upserts": "update-pool.f32"}


def vecs(path, dtype, dimension=None):
    raw = np.memmap(path, dtype="<i4", mode="r")
    width = int(raw[0])
    check.require(width > 0 and len(raw) % (width + 1) == 0 and
                  (dimension is None or width == dimension), f"Invalid layout: {path}")
    rows = raw.reshape(-1, width + 1)
    check.require(np.all(rows[:, 0] == width), f"Inconsistent row widths: {path}")
    return rows[:, 1:].view(dtype)


def sift(args, output):
    files = {key: args.source / f"sift_{key}.{'ivecs' if key == 'groundtruth' else 'fvecs'}"
             for key in ("base", "query", "learn", "groundtruth")}
    base = vecs(files["base"], "<f4", 128)
    queries = vecs(files["query"], "<f4", 128)
    pool = vecs(files["learn"], "<f4", 128)
    truth = vecs(files["groundtruth"], "<i4")
    check.require(len(base) == 1_000_000 and len(queries) == len(truth) == 10_000 and
                  truth.shape[1] >= 10 and np.all((truth >= 0) & (truth < len(base))),
                  "Unexpected TEXMEX SIFT1M shapes")
    count = args.rows or len(base)
    check.require(10 < count <= len(base), "Invalid SIFT1M subset size")
    rng = np.random.Generator(np.random.PCG64(args.seed))
    selection = (np.arange(count, dtype="<u8") if count == len(base) else
                 np.sort(rng.choice(len(base), size=count, replace=False)).astype("<u8"))
    selection.tofile(output / "base-selection.u64")
    (selection + 1).tofile(output / FILES["ids"])
    with (output / FILES["vectors"]).open("xb") as target:
        for start in range(0, count, 8192):
            block = base[selection[start:start + 8192]]
            check.require(np.isfinite(block).all(), "SIFT1M base contains non-finite values")
            target.write(block.tobytes())
    check.require(np.isfinite(queries).all(), "SIFT1M queries contain non-finite values")
    queries.astype("<f4").tofile(output / FILES["queries"])
    (1 + np.arange(len(queries), dtype="<u8")).tofile(output / FILES["query_ids"])
    selected_pool = pool[:4096]
    check.require(np.isfinite(selected_pool).all(), "SIFT1M learn set contains non-finite values")
    selected_pool.astype("<f4").tofile(output / FILES["upserts"])
    manifest = {"group": "sift1m", "count": count, "dimension": 128, "seed": args.seed,
                "nominal": count == len(base), "selection": "base-selection.u64",
                "selection_sha256": check.digest(output / "base-selection.u64"),
                "source_files": {path.name: check.digest(path) for path in files.values()},
                "source_archive_sha256": check.digest(args.archive) if args.archive else None}
    if manifest["nominal"]:
        # Raw top 10 in logical ID space. The source file can be kept separately.
        (truth[:, :10].astype("<u8") + 1).tofile(output / "public-top10.u64")
        manifest["public_top10_sha256"] = check.digest(output / "public-top10.u64")
    return manifest


def deepest_english_path(node):
    if node.get("lang") != "en" or not node.get("text") or not node.get("message_id"):
        return []
    replies = [deepest_english_path(reply) for reply in node.get("replies", [])]
    tail = min(replies, key=lambda path: (-len(path), path[0]["message_id"] if path else ""),
               default=[])
    return [node, *tail]


def agent(args, output):
    # The user stages a Hugging Face snapshot whose directory is the full commit ID.
    check.require(args.model.name == BGE_REVISION, "Expected the pinned BGE snapshot directory")
    check.require(args.source.name == "2023-04-12_oasst_ready.trees.jsonl.gz" and
                  args.source.parent.name == OASST_REVISION, "Expected the pinned OASST1 snapshot")
    from transformers import AutoModel, AutoTokenizer
    import torch

    torch.set_num_threads(1)
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    model = AutoModel.from_pretrained(args.model, local_files_only=True,
                                     use_safetensors=True).eval()
    partitions = [[], [], []]
    seen = set()
    with gzip.open(args.source, "rt", encoding="utf-8") as source:
        for index, line in enumerate(source):
            item = json.loads(line)
            path = deepest_english_path(item.get("prompt", item))
            if len(path) < 3:
                continue
            root_id = path[0]["message_id"]
            if root_id in seen:
                continue
            seen.add(root_id)
            bucket = int.from_bytes(hashlib.sha256(f"{args.seed}:{root_id}".encode()).digest()[:4],
                                    "little") % 10
            partition = 0 if bucket < 8 else 1 if bucket == 8 else 2
            for turn, node in enumerate(path):
                partitions[partition].append((str((index + 1) * (1 << 20) + turn),
                                              root_id, node["message_id"], turn, node["text"]))
    if args.rows:
        partitions[0] = partitions[0][:args.rows]
    check.require(len(partitions[0]) > 10 and all(partitions), "Missing Agent dataset partition")
    for kind, rows in zip(("vectors", "upserts", "queries"), partitions):
        with (output / FILES[kind]).open("xb") as target:
            with torch.inference_mode():
                for offset in range(0, len(rows), args.batch):
                    texts = [item[-1] for item in rows[offset:offset + args.batch]]
                    encoded = tokenizer(texts, padding=True, truncation=True,
                                        max_length=512, return_tensors="pt")
                    values = torch.nn.functional.normalize(
                        model(**encoded).last_hidden_state[:, 0, :].float(), dim=1).numpy()
                    check.require(values.shape[1] == 384 and np.isfinite(values).all() and
                                  np.allclose(np.linalg.norm(values, axis=1), 1.0, atol=2e-6),
                                  "BGE did not produce normalized 384D vectors")
                    target.write(values.astype("<f4", copy=False).tobytes())
    for kind, rows in (("ids", partitions[0]), ("query_ids", partitions[2])):
        np.array([int(row[0]) for row in rows], dtype="<u8").tofile(output / FILES[kind])
    mapping = output / "message-map.jsonl"
    fx.dump_rows(mapping, ({"split": split, "row": index, "id": row[0], "tree": row[1],
                            "message": row[2], "turn": row[3]}
                           for split, rows in zip(("initial", "write", "query"), partitions)
                           for index, row in enumerate(rows)))
    return {"group": "agent", "count": len(partitions[0]), "dimension": 384, "seed": args.seed,
            "nominal": args.rows is None, "oasst_revision": OASST_REVISION,
            "bge_revision": BGE_REVISION, "tree_archive_sha256": check.digest(args.source),
            "message_map_sha256": check.digest(mapping),
            "model_files": {path.name: check.digest(path) for path in args.model.iterdir()
                            if path.is_file()},
            "encoder": {name: importlib.metadata.version(name)
                        for name in ("numpy", "torch", "transformers")},
            "max_length": 512, "pooling": "normalized CLS", "threads": 1,
            "batch_size": args.batch}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=("sift1m", "agent"))
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--archive", type=Path, help="Original sift.tar.gz if available")
    parser.add_argument("--rows", type=int, help="Limit initial vectors for a development subset")
    parser.add_argument("--seed", type=int, default=20261128)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--batch", type=int, default=32)
    args = parser.parse_args()
    if args.group == "agent" and not args.model:
        parser.error("agent requires --model pointing to the pinned local BGE snapshot")
    args.output.mkdir(parents=True, exist_ok=False)
    manifest = sift(args, args.output) if args.group == "sift1m" else agent(args, args.output)
    manifest["sha256"] = {key: check.digest(args.output / name) for key, name in FILES.items()}
    fx.dump(args.output / "dataset.json", manifest)


if __name__ == "__main__":
    main()
