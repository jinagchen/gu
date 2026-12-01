import unittest

import numpy as np

from .check import squared_l2
from .packed_snapshot import RawBase, Snapshot, _IntegerTruth


class IntegerTruthTest(unittest.TestCase):
    def test_ties_and_old_versions_match_float64_at_every_prefix(self):
        base = RawBase.__new__(RawBase)
        vectors = np.zeros((13, 128), dtype="<f4")
        vectors[4:].fill(256)
        base.vectors = vectors
        base.ids = np.arange(1, 14, dtype="<u8")
        batched, scanned = Snapshot(base), Snapshot(base)
        queries = {1: vectors[0], 2: vectors[-1], 3: np.full(128, 128)}
        updates = {(1, 1): vectors[-1], (14, 2): vectors[0], (1, 3): vectors[0],
                   (2, 4): vectors[-1]}
        batched.integer_truth = _IntegerTruth.create(base, queries, updates, k=3)
        self.assertIsNotNone(batched.integer_truth)
        self.assertIsNone(_IntegerTruth.create(base, {1: np.full(128, .5)}, updates, k=3))
        self.assertIsNone(_IntegerTruth.create(base, {1: np.full(128, 257)}, updates, k=3))

        def compare():
            for query_id, query in queries.items():
                self.assertEqual(batched.exact(query, 3, squared_l2, query_id),
                                 scanned.exact(query, 3, squared_l2, query_id))

        compare()
        for (identifier, version), vector in updates.items():
            batched.apply(identifier, version, vector)
            scanned.apply(identifier, version, vector)
            compare()


if __name__ == "__main__":
    unittest.main()
