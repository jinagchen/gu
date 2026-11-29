"""Disk backed base vectors and exact float64 scan for large evaluations."""

from collections.abc import Mapping
from heapq import nsmallest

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

    def apply(self, identifier, version, vector):
        if identifier not in self.changes and identifier not in self.base:
            self.added += 1
        self.changes[identifier] = version, vector

    def __getitem__(self, identifier):
        if identifier in self.changes:
            return self.changes[identifier]
        return self.base[identifier]

    def __len__(self):
        return self.added + len(self.base)

    def __iter__(self):
        yield from self.changes
        yield from (identifier for identifier in self.base if identifier not in self.changes)

    def exact(self, query, k, squared_l2):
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
