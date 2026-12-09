"""Identify definitions by exact table and breakpoint bytes from a reference project."""

from dataclasses import dataclass, replace
from itertools import combinations

from .changes import payload_locations
from .definitions import ImportResult
from .document import load_project
from .maps import CODECS, MapDef


@dataclass(frozen=True)
class Region:
    start: int
    count: int
    width: int
    stride: int

    @property
    def end(self):
        return self.start + (self.count - 1) * self.stride + self.width

    @property
    def packed(self):
        return self.count == 1 or self.width == self.stride


def _regions(m):
    major, minor = (m.cols, m.rows) if m.column_major else (m.rows, m.cols)
    parts = {"table": Region(m.offset, major, minor * m.width, m.stride)}
    for key, axis, n in (("x", m.x, m.cols), ("y", m.y, m.rows)):
        if axis.offset is not None:
            width = CODECS[axis.dtype, axis.endian].size
            parts[key] = Region(axis.offset, n, width, axis.stride or width)
    return parts


def _occurrences(original, image, region):
    if region.packed:
        return payload_locations(image, original[region.start : region.end])
    # Padding can change independently of the cells. Search for a representative
    # stored row and verify every cell-bearing run at its actual byte stride.
    sample_indexes = {0, region.count // 2, region.count - 1}

    def chunk(i):
        start = region.start + i * region.stride
        return original[start : start + region.width]

    anchor_idx = max(sorted(sample_indexes), key=lambda i: len(set(chunk(i))))
    anchor = chunk(anchor_idx)
    shift = anchor_idx * region.stride
    length = region.end - region.start
    offsets = []
    cursor = 0
    while True:
        hit = image.find(anchor, cursor)
        if hit < 0:
            break
        cursor = hit + 1
        target = hit - shift
        if target < 0 or target + length > len(image):
            continue
        for i in range(region.count):
            start = target + i * region.stride
            if image[start : start + region.width] != chunk(i):
                break
        else:
            offsets.append(target)
            if len(offsets) == 2:
                break
    return tuple(offsets)


class ReferenceMatcher:
    """Cache shared axes across the maps in one file comparison."""

    def __init__(self, original, target):
        self.original = original
        self.target = target
        self.identical = original == target
        self.cache = {}

    def locate(self, region):
        if region not in self.cache:
            target_hits = _occurrences(self.original, self.target, region)
            if not target_hits:
                answer = None, "no complete match"
            elif len(target_hits) > 1:
                answer = None, "multiple matches in destination"
            elif len(_occurrences(self.original, self.original, region)) != 1:
                answer = None, "multiple matches in reference"
            else:
                answer = target_hits[0], ""
            self.cache[region] = answer
        return self.cache[region]

    def relocate(self, m):
        m.validate(len(self.original))
        if self.identical:
            return m
        parts = _regions(m)
        located = {key: self.locate(part) for key, part in parts.items()}
        proposals = {key: set() for key in parts}
        # A repeated axis can still be located if an entire span containing it
        # and another map component occurs exactly once on both sides.
        for k1, k2 in combinations(parts, 2):
            if all(located[k][0] is not None for k in (k1, k2)):
                continue
            if any(located[k][1] == "no complete match" for k in (k1, k2)):
                continue
            left = min(parts[k1].start, parts[k2].start)
            right = max(parts[k1].end, parts[k2].end)
            source_span = Region(left, 1, right - left, right - left)
            offset, _ = self.locate(source_span)
            if offset is None:
                continue
            delta = offset - left
            if any(
                located[k][0] is not None and located[k][0] != parts[k].start + delta
                for k in (k1, k2)
            ):
                continue
            for key in (k1, k2):
                proposals[key].add(parts[key].start + delta)
        offsets = {}
        failures = []
        for key, (position, reason) in located.items():
            if position is None and len(proposals[key]) == 1:
                position = next(iter(proposals[key]))
            if position is None:
                if len(proposals[key]) > 1:
                    reason = "conflicting exact context matches"
                failures.append(f"{key.upper()}: {reason}")
            else:
                offsets[key] = position
        if failures:
            raise ValueError(", ".join(failures))
        definition = replace(
            m,
            offset=offsets["table"],
            x=replace(m.x, offset=offsets["x"]) if "x" in offsets else m.x,
            y=replace(m.y, offset=offsets["y"]) if "y" in offsets else m.y,
        )
        definition.validate(len(self.target))
        return definition


def recognize_reference_maps(path, target_original):
    """Return proven definitions and per-map reasons for the remaining misses."""
    donor, records = load_project(path)
    matcher = ReferenceMatcher(donor.original, target_original)
    result = ImportResult()
    for index, record in enumerate(records, 1):
        try:
            result.maps.append(matcher.relocate(MapDef.from_dict(record)))
        except (ValueError, KeyError, TypeError, IndexError, OverflowError) as error:
            label = record.get("name") or f"Map {index}"
            result.warnings.append(f"{label}: {error}")
    if not records:
        result.warnings.append("The reference project contains no map definitions.")
    return result
