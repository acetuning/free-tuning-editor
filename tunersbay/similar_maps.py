"""Search registered and detected maps using every raw cell in logical table order."""

import sys
from array import array
from math import isfinite

from .maps import FORMATS


def same_axis_addresses(source, target):
    for axis, count in (("x", source.cols), ("y", source.rows)):
        if count <= 1:
            continue
        a, b = getattr(source, axis), getattr(target, axis)
        if a.offset is None or a.offset != b.offset:
            return False
    return True


def similar_maps(source, candidates, image, tolerance, *, match_axes=False):
    """Return (definition, maximum deviation in percent of reference span)."""
    if not isfinite(tolerance) or tolerance < 0:
        raise ValueError("Enter a nonnegative tolerance")
    source.validate(len(image))
    rows, cols = source.rows, source.cols
    reference = array(
        FORMATS[source.dtype],
        (source.raw(image, r, c) for r in range(rows) for c in range(cols)),
    )
    if not all(isfinite(x) for x in reference):
        raise ValueError("The reference map contains nonfinite values")
    lo, hi = min(reference), max(reference)
    # Halving extreme floats keeps both their range and pair differences finite.
    halve = (
        source.dtype.startswith("f") and max(abs(lo), abs(hi)) > sys.float_info.max / 4
    )
    if halve:
        lo, hi = lo / 2, hi / 2
    span = hi - lo or abs(lo) or 1
    matches, seen = [], set()
    for other in candidates:
        if other.offset == source.offset or (other.rows, other.cols, other.dtype) != (
            rows,
            cols,
            source.dtype,
        ):
            continue
        if match_axes and not same_axis_addresses(source, other):
            continue
        if other in seen:
            continue
        seen.add(other)
        largest = 0
        for index, expected in enumerate(reference):
            r, c = divmod(index, cols)
            actual = other.raw(image, r, c)
            if not isfinite(actual):
                break
            if halve:
                actual, expected = actual / 2, expected / 2
            largest = max(largest, abs(actual - expected))
            if largest > span * (tolerance / 100):
                break
        else:
            matches.append((other, 100 * (largest / span)))
    return sorted(matches, key=lambda match: (match[1], match[0].offset, match[0].name))
