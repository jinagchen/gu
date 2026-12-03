"""Exercise the offline answer generator with small binary fixtures."""

import json
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).with_name("stage8-answers.py")


def write(sequence, operation, identifier, row):
    return {
        "status": "ok",
        "sequence": str(sequence),
        "operation": operation,
        "id": str(identifier),
        "payload": {"row": str(row)},
    }


def query(operation_id, identifier, snapshot):
    return {
        "status": "ok",
        "operation_id": operation_id,
        "query_id": str(identifier),
        "snapshot_sequence": str(snapshot),
    }


class Stage8AnswersTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.run_dir = Path(temporary.name)
        self.answers = self.run_dir / "ground-truth.jsonl"

    def make_run(self, *, base, queries, payload, writes, observed, k):
        config = {
            "run_id": "stage8-answers-regression",
            "dataset": {
                "dimension": 2,
                "vector_count": str(len(base)),
                "ids": "base.u64",
                "vectors": "base.f32",
                "updates": "payload.f32",
                "query_count": str(len(queries)),
                "query_ids": "queries.u64",
                "queries": "queries.f32",
            },
            "search": {"k": k},
        }
        (self.run_dir / "run-config.json").write_text(json.dumps(config), encoding="utf-8")
        for stem, pairs in (("base", base), ("queries", queries)):
            (self.run_dir / f"{stem}.u64").write_bytes(
                b"".join(struct.pack("<Q", identifier) for identifier, _ in pairs))
            (self.run_dir / f"{stem}.f32").write_bytes(
                b"".join(struct.pack("<2f", *vector) for _, vector in pairs))
        (self.run_dir / "payload.f32").write_bytes(
            b"".join(struct.pack("<2f", *vector) for vector in payload))
        for name, rows in (("writes", writes), ("queries", observed)):
            (self.run_dir / f"{name}.jsonl").write_text(
                "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def generate(self):
        return subprocess.run(
            [sys.executable, str(SCRIPT), "--run", str(self.run_dir)],
            capture_output=True, encoding="utf-8", timeout=30,
        )

    def read_answers(self):
        result = self.generate()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return [json.loads(line) for line in self.answers.read_text(encoding="utf-8").splitlines()]

    def test_each_snapshot_keeps_one_vector_per_id(self):
        self.make_run(
            base=[(1, (0, 0))],
            queries=[(900, (10, 0)), (7, (-10, 0))],
            payload=[(10, 0), (-10, 0), (10, 0), (-10, 0), (11, 0), (10, 0)],
            writes=[
                write(5, "upsert", 0, 4),
                write(2, "upsert", 2, 1),
                {"status": "rejected"},
                write(4, "upsert", 0, 3),
                write(1, "insert", 2, 0),
                write(6, "upsert", 1, 5),
                write(3, "upsert", 0, 2),
            ],
            observed=[
                query("s4", 7, 4), query("s0", 900, 0), query("s2-old-near", 900, 2),
                query("s5", 7, 5), query("s1", 900, 1), query("s2-new-near", 7, 2),
                query("s3", 900, 3), query("s6", 900, 6), {"status": "rejected"},
            ],
            k=6,
        )
        fields = ("operation_id", "query_id", "snapshot_sequence", "live_vectors", "top_k_ids")
        self.assertEqual(
            [tuple(row[field] for field in fields) for row in self.read_answers()],
            [
                ("s0", "900", "0", "1", ["1"]),
                ("s1", "900", "1", "2", ["2", "1"]),
                ("s2-old-near", "900", "2", "2", ["1", "2"]),
                ("s2-new-near", "7", "2", "2", ["2", "1"]),
                ("s3", "900", "3", "3", ["0", "1", "2"]),
                ("s4", "7", "4", "3", ["0", "2", "1"]),
                ("s5", "7", "5", "3", ["2", "1", "0"]),
                ("s6", "900", "6", "3", ["1", "0", "2"]),
            ],
        )

    def test_distance_keeps_float64_precision(self):
        # The distances differ by one, which would round to a tie in float32.
        self.make_run(
            base=[(9, (10000, 0)), (3, (10000, 1))],
            queries=[(73, (0, 0))],
            payload=[],
            writes=[],
            observed=[query("q", 73, 0)],
            k=1,
        )
        [answer] = self.read_answers()
        self.assertEqual(answer["live_vectors"], "2")
        self.assertEqual(answer["top_k_ids"], ["9"])

    def test_duplicate_successful_insert_rejects_the_ledger(self):
        self.make_run(
            base=[(1, (0, 0))],
            queries=[(5, (0, 0))],
            payload=[(1, 0), (2, 0)],
            writes=[write(2, "insert", 2, 1), write(1, "insert", 2, 0)],
            observed=[query("before-duplicate", 5, 0)],
            k=3,
        )
        result = self.generate()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Successful insert repeats existing ID 2 at sequence 2", result.stderr)
        self.assertFalse(self.answers.exists())


if __name__ == "__main__":
    unittest.main()
