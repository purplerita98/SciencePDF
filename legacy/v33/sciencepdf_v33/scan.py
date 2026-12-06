"""Conservative, OCR-free region proposals for upright scientific scans."""

from __future__ import annotations

from io import BytesIO
from typing import TypedDict

import numpy as np
from PIL import Image
from scipy import ndimage as ndi


class ScanRegion(TypedDict):
    kind: str
    bbox: list[int]
    warnings: list[str]


Box = tuple[int, int, int, int]


def _spans(values: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(values.astype(np.int8), prepend=0, append=0))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def _boxes(mask: np.ndarray) -> list[Box]:
    labels, _ = ndi.label(mask, structure=np.ones((3, 3), dtype=bool))
    return [(x.start, y.start, x.stop, y.stop) for y, x in ndi.find_objects(labels)]


def _pad(box: Box, pad: int, width: int, height: int) -> list[int]:
    x, y, r, b = box
    return [max(0, x - pad), max(0, y - pad), min(width, r + pad), min(height, b + pad)]


def _rules(ink: np.ndarray, length: int, gap: int) -> np.ndarray:
    # Bridge small dropout along a stroke, not between neighboring rows.
    closed = ndi.maximum_filter1d(ink, gap, axis=1)
    closed = ndi.minimum_filter1d(closed, gap, axis=1)
    seeds = ndi.minimum_filter1d(closed, length, axis=1, mode="constant")
    return ndi.maximum_filter1d(seeds, length, axis=1, mode="constant")


def _table_boxes(ink: np.ndarray, unit: int) -> list[Box]:
    height, width = ink.shape
    gap = max(1, (unit // 4) | 1)
    h = _rules(ink, max(15, 4 * unit) | 1, gap)
    v = _rules(ink.T, max(12, 3 * unit) | 1, gap).T
    # Reject the book/page border and wide filled bands before connecting rules.
    hparts = [b for b in _boxes(h) if b[3] - b[1] <= max(4, unit // 2)]
    vparts = [b for b in _boxes(v) if b[2] - b[0] <= max(4, unit // 2)
              and b[3] - b[1] < .65 * height]
    h[:] = False
    v[:] = False
    for x, y, r, b in hparts:
        h[y:b, x:r] = True
    for x, y, r, b in vparts:
        v[y:b, x:r] = True
    join = max(1, round(unit * .22))
    connected = ndi.maximum_filter(h | v, 2 * join + 1)
    result = []
    for left, top, right, bottom in _boxes(connected):
        hh = h[top:bottom, left:right]
        vv = v[top:bottom, left:right]
        if not hh.any() or not vv.any():
            continue
        if not (ndi.maximum_filter(hh, 2 * join + 1) & vv).any():
            continue
        yy, xx = np.nonzero(hh | vv)
        x, y, r, b = left + xx.min(), top + yy.min(), left + xx.max() + 1, top + yy.max() + 1
        if (r - x < 4 * unit or b - y < 3 * unit
                or x <= join or y <= join or r >= width - join or b >= height - join):
            continue
        # Require printed material in multiple rows, and in at least two
        # rule-separated strips across repeated rows. No cells are serialized.
        patch = ink[y:b, x:r]
        # Tonal streaks in dark shaded panels can look like intersecting rules.
        if patch.mean() > .32:
            continue
        body = patch & ~(hh | vv)[y-top:b-top, x-left:r-left]
        occupied = ndi.binary_closing(body.sum(axis=1) >= 3, structure=np.ones(3))
        rows = [(a, z) for a, z in _spans(occupied) if z - a >= max(3, unit // 3)]
        cols = _spans(v[y:b, x:r].sum(axis=0) >= 2 * unit)
        bounds = [0] + [(a + z) // 2 for a, z in cols] + [r - x]
        populated_rows = sum(
            sum(np.count_nonzero(body[a:z, l:s]) >= max(6, round(.65 * unit))
                for l, s in zip(bounds, bounds[1:]) if s - l >= unit) >= 2
            for a, z in rows
        )
        if populated_rows >= 2:
            result.append((int(x), int(y), int(r), int(b)))
    return result


def _relation(mask: np.ndarray, strokes: list[Box], unit: int) -> bool:
    """Look for an equals-like pair flanked by ink on the same line."""
    short = [(x, y, r, b) for x, y, r, b in strokes
             if b - y <= max(2, unit // 4) and r - x <= 2 * unit]
    for i, (x, y, r, b) in enumerate(short):
        for sx, sy, sr, sb in short[i + 1:]:
            if not (0 < sy - b <= max(3, unit // 2)
                    and max(abs(x - sx), abs(r - sr)) <= max(1, unit // 6)):
                continue
            band = mask[max(0, y - unit // 2):sb + unit // 2]
            if (np.count_nonzero(band[:, max(0, x - 3 * unit):x]) >= unit
                    and np.count_nonzero(band[:, r:r + 3 * unit]) >= unit):
                return True
    return False


def _display_boxes(ink: np.ndarray, unit: int) -> list[Box]:
    """Propose isolated math with fraction-like or equals-like strokes.

    On purpose, indentation alone is not evidence of math: headings, lists
    and examples often share the same layout. Baseline-only math may be missed.
    """
    height, width = ink.shape
    content = np.flatnonzero(ink.sum(axis=0) >= 3)
    if not content.size:
        return []
    left, right = np.percentile(content, [5, 95])
    runs = _spans(ndi.maximum_filter1d(ink.sum(axis=1) >= 2, 2 * unit + 1))
    strokes = _rules(ink, max(7, round(.9 * unit)) | 1, 1)
    result = []
    for a, z in runs:
        y, b = a + unit, z - unit
        if y < 2 * unit or b > height - 2 * unit or not unit // 2 <= b - y <= 7 * unit:
            continue
        ys, xs = np.nonzero(ink[y:b])
        if not xs.size:
            continue
        x, r = int(xs.min()), int(xs.max()) + 1
        if not (r - x <= .62 * (right - left) and x > left + unit
                and abs((x + r - left - right) / 2) < .16 * (right - left)):
            continue
        box = (x, y + int(ys.min()), r, y + int(ys.max()) + 1)
        mask = ink[y:b, x:r]
        parts = _boxes(strokes[y:b, x:r])
        if b - y <= 2 * unit and _relation(mask, parts, unit):
            result.append(box)
            continue
        if b - y < 2 * unit:
            continue
        for sx, sy, sr, sb in parts:
            if not (sb - sy <= max(3, unit // 3) and 1.35 * unit <= sr - sx <= 7 * unit):
                continue
            clearance = max(1, unit // 6)
            above = mask[max(0, sy - 2 * unit):max(0, sy - clearance), sx:sr]
            below = mask[sb + clearance:sb + clearance + 2 * unit, sx:sr]
            if np.count_nonzero(above) >= unit and np.count_nonzero(below) >= unit:
                result.append(box)
                break
    return result


def detect_scan(png: bytes) -> list[ScanRegion]:
    """Return deterministic table/display proposals in original render pixels.

    Coordinates are half-open [left, top, right, bottom], clipped to the PNG.
    Tables are ruled-region proposals, not cell extraction. The detector does
    not read OCR/PDF text, repair skew, or infer a missing table structure.
    Invalid images raise Pillow's decode exception.
    """
    with Image.open(BytesIO(png), formats=["PNG"]) as image:
        rgba = image.convert("RGBA")
        gray = np.asarray(Image.alpha_composite(Image.new("RGBA", image.size, "white"), rgba).convert("L"))
    height, width = gray.shape
    paper = int(np.median(gray))
    ink = gray <= min(205, paper - 36)
    # Ignore narrow outer scanner-edge debris; keep coordinates in-place.
    ox, oy = max(1, width // 50), max(1, height // 50)
    ink[:, :ox] = ink[:, -ox:] = False
    ink[:oy, :] = ink[-oy:, :] = False
    if not ink.any():
        return []
    glyphs = [b - y for x, y, r, b in _boxes(ink)
              if 4 <= b - y <= max(12, height // 32) and 2 <= r - x <= 2 * (b - y)]
    unit = max(5, round(np.median(glyphs))) if glyphs else max(5, height // 90)
    tables = _table_boxes(ink, unit)
    display_ink = ink.copy()
    for box in tables:
        x, y, r, b = _pad(box, unit, width, height)
        display_ink[y:b, x:r] = False
    displays = _display_boxes(display_ink, unit)
    regions: list[ScanRegion] = []
    for kind, boxes, warning in (("table", tables, "scan_table_region_only"),
                                  ("display", displays, "scan_display_geometry_only")):
        for box in boxes:
            regions.append({"kind": kind, "bbox": _pad(box, max(2, round(unit * .22)), width, height),
                            "warnings": [warning]})
    return sorted(regions, key=lambda region: (region["bbox"][1], region["bbox"][0], region["kind"]))
