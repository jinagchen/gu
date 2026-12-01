"""Disk backed base vectors and exact float64 scan for large evaluations."""

from collections.abc import Mapping
from heapq import nsmallest
from math import isqrt

import numpy as np


class RawBase(Mapping):
    def __init__(self, vectors, ids, count, dimension):
        if vectors.stat().st_size != count * dimension * 4 or ids.stat().st_size != count * 8:
            raise ValueError("Declared base shape differs from the raw files")
        self.ids = np.memmap(ids, mode="r", dtype="<u8", shape=(count,))
        self.vectors = np.memmap(vectors, mode="r", dtype="<f4", shape=(count, dimension))
        if not self.ids[0] or np.any(self.ids[1:] <= self.ids[:-1]):
            raise ValueError("Scale evaluation requires sorted unique positive base IDs")
        for offset in range(0, count, 8192):
            if not np.isfinite(self.vectors[offset:offset + 8192]).all():
                raise ValueError("Base contains a non-finite vector")

    def __len__(self):
        return len(self.ids)

    def __iter__(self):
        return (int(value) for value in self.ids)

    def __getitem__(self, identifier):
        if identifier < 0 or identifier > 2**64 - 1:
            raise KeyError(identifier)
        position = self.ids.searchsorted(np.uint64(identifier))
        if position == len(self.ids) or int(self.ids[position]) != identifier:
            raise KeyError(identifier)
        return 0, self.vectors[position]


class Snapshot(Mapping):
    def __init__(self, base):
        self.base = base
        self.changes = {}
        self.added = 0
        self.integer_truth = None

    def apply(self, identifier, version, vector):
        if identifier not in self.changes and identifier not in self.base:
            self.added += 1
        self.changes[identifier] = version, vector
        if self.integer_truth is not None:
            self.integer_truth.apply(identifier, version)

    def __getitem__(self, identifier):
        if identifier in self.changes:
            return self.changes[identifier]
        return self.base[identifier]

    def __len__(self):
        return self.added + len(self.base)

    def __iter__(self):
        yield from self.changes
        yield from (identifier for identifier in self.base if identifier not in self.changes)

    def prepare_exact(self, queries, updates, k):
        if isinstance(self.base, RawBase) and len(self.base) >= 32768 and len(queries) >= 32:
            self.integer_truth = _IntegerTruth.create(self.base, queries, updates, k)

    def exact(self, query, k, squared_l2, query_id=None):
        if (self.integer_truth is not None and k == self.integer_truth.k and
                query_id in self.integer_truth.fixed):
            return self.integer_truth.exact(query_id, query, k)
        if not isinstance(self.base, RawBase):
            return nsmallest(k, ((squared_l2(query, vector), identifier, version)
                                for identifier, (version, vector) in self.items()))
        base = self.base
        best = []
        changed = np.fromiter(self.changes, dtype="<u8", count=len(self.changes))
        overwritten = base.ids.searchsorted(changed)
        in_range = overwritten < len(base)
        overwritten = overwritten[in_range]
        overwritten = np.sort(overwritten[base.ids[overwritten] == changed[in_range]])
        for offset in range(0, len(base), 8192):
            ids = base.ids[offset:offset + 8192]
            differences = base.vectors[offset:offset + len(ids)].astype(np.float64) - query
            differences *= differences
            distances = differences.sum(axis=1)
            for row in overwritten[overwritten.searchsorted(offset):
                                   overwritten.searchsorted(offset + len(ids))]:
                distances[row - offset] = np.inf
            if len(distances) > k:
                cutoff = np.partition(distances, k - 1)[k - 1]
                candidates = np.flatnonzero(distances <= cutoff)
            else:
                candidates = range(len(distances))
            best = nsmallest(k, best + [(float(distances[i]), int(ids[i]), 0)
                                        for i in candidates if np.isfinite(distances[i])])
        return nsmallest(k, best + [(squared_l2(query, vector), identifier, version)
                                   for identifier, (version, vector) in self.changes.items()])


class _IntegerTruth:
    """Cache exact Top-K of rows that cannot change during this evaluation."""

    @classmethod
    def create(cls, base, queries, updates, k):
        dimension = base.vectors.shape[1]
        maximum = isqrt((1 << 24) // (2 * dimension))
        query_ids = list(queries)
        query_rows = np.asarray(list(queries.values()), dtype=np.float32)
        update_rows = np.asarray(list(updates.values()), dtype=np.float32).reshape(-1, dimension)

        def exact_float32(rows):
            # With non-negative integer coordinates in this range, every
            # product and sum in ||x||² + ||q||² - 2 x·q is an integer <= 2**24.
            return ((rows >= 0).all() and (rows <= maximum).all() and
                    np.equal(rows, np.trunc(rows)).all())

        if not exact_float32(query_rows) or not exact_float32(update_rows):
            return None
        for offset in range(0, len(base), 8192):
            if not exact_float32(base.vectors[offset:offset + 8192]):
                return None
        return cls(base, query_ids, query_rows, updates, update_rows, k)

    def __init__(self, base, query_ids, queries, updates, update_rows, k):
        self.k = k
        # Keep every possibly overwritten row out of the reusable Top-K.
        # Its original version remains eligible until its first update.
        changed = np.asarray(sorted({key[0] for key in updates}), dtype=np.uint64)
        positions = base.ids.searchsorted(changed)
        in_range = positions < len(base)
        positions = positions[in_range]
        positions = positions[base.ids[positions] == changed[in_range]]
        mutable_keys = [(int(base.ids[row]), 0) for row in positions] + list(updates)
        self.mutable = np.concatenate((base.vectors[positions], update_rows))
        self.mutable_norms = np.einsum("ij,ij->i", self.mutable, self.mutable)
        self.keys = mutable_keys
        self.positions = {key: row for row, key in enumerate(mutable_keys)}
        self.live = {identifier: row for row, (identifier, _) in
                     enumerate(mutable_keys[:len(positions)])}

        norms = np.einsum("ij,ij->i", base.vectors, base.vectors)
        query_norms = np.einsum("ij,ij->i", queries, queries)
        self.fixed = {}
        for start in range(0, len(query_ids), 64):
            stop = min(start + 64, len(query_ids))
            best = [[] for _ in range(stop - start)]
            for offset in range(0, len(base), 8192):
                end = min(offset + 8192, len(base))
                scores = queries[start:stop] @ base.vectors[offset:end].T
                scores *= -2
                scores += norms[offset:end]
                scores += query_norms[start:stop, None]
                masked = positions[positions.searchsorted(offset):positions.searchsorted(end)]
                scores[:, masked - offset] = np.inf
                ids = base.ids[offset:end]
                size = min(k, len(ids))
                cutoffs = np.partition(scores, size - 1, axis=1)[:, size - 1]
                for row, (distances, cutoff) in enumerate(zip(scores, cutoffs)):
                    candidates = np.flatnonzero((distances <= cutoff) & np.isfinite(distances))
                    best[row] = nsmallest(k, best[row] + [
                        (float(distances[i]), int(ids[i]), 0) for i in candidates])
            self.fixed.update(zip(query_ids[start:stop], best))

    def apply(self, identifier, version):
        self.live[identifier] = self.positions[identifier, version]

    def exact(self, query_id, query, k):
        if not self.live:
            return self.fixed[query_id]
        rows = np.fromiter(self.live.values(), dtype=np.intp, count=len(self.live))
        vector = np.asarray(query, dtype=np.float32)
        differences = self.mutable[rows] @ vector
        differences *= -2
        differences += self.mutable_norms[rows]
        differences += vector @ vector
        size = min(k, len(rows))
        cutoff = np.partition(differences, size - 1)[size - 1]
        candidates = np.flatnonzero(differences <= cutoff)
        return nsmallest(k, self.fixed[query_id] + [
            (float(differences[i]), *self.keys[rows[i]]) for i in candidates])
