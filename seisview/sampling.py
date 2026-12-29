"""Deterministic, bounded display samples. Scientific analyses use the original data."""
from functools import lru_cache

import numpy as np


VOLUME_BUDGET = 131_072
PANEL_BUDGET = 50_000
LIMIT_BUDGET = 4 * PANEL_BUDGET


@lru_cache(maxsize=12)
def _indices(shape, count):
    # One independently jittered index per equal-population stratum. A
    # constant stride can miss periodic arrivals or repeatedly hit one row.
    size = int(np.prod(shape))
    edges = np.arange(count+1, dtype=np.int64) * size // count
    rng = np.random.default_rng(7351)
    indices = rng.integers(edges[:-1], edges[1:], dtype=np.intp)
    return np.unravel_index(indices, shape)


def section_sample(data, count=PANEL_BUDGET):
    """Bound work even on strided views; stratify across both image axes."""
    a = np.asarray(data)
    if a.size <= count:
        return a.ravel()
    # Use a canonical orientation for rectangular sections and their transpose.
    if a.ndim == 2 and a.shape[0] < a.shape[1]:
        a = a.T
    return a[_indices(a.shape, count)]


def volume_sample(data):
    """Select at most 256 local runs in storage order before touching the data.

    On a mapped S × R × 1024 float32 cube one time plane touches every
    4 KiB page. Instead collect 512 neighboring values per stratum, rotating
    the start within each to avoid locking onto the same part of each trace.
    """
    a = np.asarray(data)
    if a.size <= VOLUME_BUDGET:
        values = a.ravel()
    else:
        # The logical axis order can differ from the on-disk order.
        a = a.transpose(sorted(range(a.ndim), key=lambda i: -abs(a.strides[i])))
        width = 512
        count = VOLUME_BUDGET // width
        edges = np.arange(count+1, dtype=np.int64) * a.size // count
        sizes = np.diff(edges)
        rng = np.random.default_rng(5741)
        offsets = rng.integers(sizes)
        runs = (offsets[:, None] + np.arange(width)) % sizes[:, None]
        indices = (edges[:-1, None] + runs).ravel()
        if a.flags.c_contiguous:
            values = a.reshape(-1)[indices]
        else:
            values = a[np.unravel_index(indices, a.shape)]
    # Never keep a reference from a statistics buffer into a mapped file.
    sample = np.array(values, dtype=np.float32, copy=True)
    sample.setflags(write=False)
    return sample
