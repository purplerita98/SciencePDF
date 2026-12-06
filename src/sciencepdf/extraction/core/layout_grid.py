"""Raster table grid projection; geometries in render pixels."""
import numpy as np


def runs(a):
    return [tuple(s) for s in np.flatnonzero(np.diff(np.r_[False, a, False])).reshape(-1, 2).tolist()]


def grid(ink, b):
    x, y, r, z = b
    a = ink[y:z, x:r].copy()
    # Remove long ruling strokes before estimating content bands.
    a[a.mean(1) > .56, :] = False
    a[:, a.mean(0) > .62] = False
    rows = [(j, k) for j, k in runs(a.sum(1) >= 2) if k - j >= 3]
    cols = [(j, k) for j, k in runs(a.sum(0) >= max(2, len(rows))) if k - j >= 2]
    merged = []
    for j, k in cols:
        if merged and j - merged[-1][1] <= max(2, (r - x) // 38):
            merged[-1][1] = k
        else:
            merged.append([j, k])
    rowbands = [[y + j, y + k] for j, k in rows]
    colbands = [[x + j, x + k] for j, k in merged]
    cuts = lambda bands, l, u: [l] + [(j[1] + k[0]) // 2 for j, k in zip(bands, bands[1:])] + [u] if bands else []
    return dict(
        row_bands=rowbands,
        column_bands=colbands,
        row_boundaries=cuts(rowbands, y, z),
        column_boundaries=cuts(colbands, x, r),
        status='geometry_unverified',
    )
