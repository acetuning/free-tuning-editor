"""ECM Titanium matrix exports and their original-image table addresses."""

import csv
from dataclasses import dataclass
import math
import re
import struct
from pathlib import Path

from ..maps import Axis, MapDef


@dataclass(frozen=True)
class Export:
    name: str
    address: int
    rows: int
    cols: int
    unit: str
    driver: str
    project: str
    x: Axis
    y: Axis
    values: tuple
    part: str


def _number(token):
    value = token.strip()
    if "," in value:
        if "." in value and value.rfind(".") > value.rfind(","):
            value = value.replace(",", "")
        else:
            value = value.replace(".", "").replace(",", ".")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"Expected a finite number, found {token!r}")
    return number


def parse(text, path):
    lines = [line for line in text.splitlines() if line.strip()]
    axis_line = next((i for i, line in enumerate(lines) if "|" in line), None)
    if axis_line is None:
        raise ValueError("Missing ECM axis header (Y|X)")
    metadata = {}
    for line in lines[:axis_line]:
        key, sep, value = line.partition(":")
        if sep:
            metadata[key.strip().upper()] = value.strip()
    for key in ("DRV", "MAP", "ADDR", "SIZE", "UNIT"):
        if key not in metadata:
            raise ValueError(f"Missing ECM field {key}")
    shape = re.fullmatch(r"(\d+)\s*[xX×]\s*(\d+)", metadata["SIZE"])
    if not shape:
        raise ValueError(f"Invalid ECM Size {metadata['SIZE']!r}")
    rows, cols = map(int, shape.groups())
    if min(rows, cols) < 1:
        raise ValueError("ECM Size must contain positive dimensions")
    address = int(metadata["ADDR"].removeprefix("$"), 16)
    matrix = csv.reader(lines[axis_line:], delimiter=";", strict=True)
    labels, *x = next(matrix)
    y_label, x_label = labels.split("|", 1)
    if len(x) != cols:
        raise ValueError(f"ECM Size specifies {cols} columns, found {len(x)} breakpoints")
    y, values = [], []
    for i, cells in enumerate(matrix, 1):
        if len(cells) != cols + 1:
            raise ValueError(f"ECM row {i} has {len(cells) - 1} cells, expected {cols}")
        y.append(_number(cells[0]))
        values.extend(_number(v) for v in cells[1:])
    if len(y) != rows:
        raise ValueError(f"ECM Size specifies {rows} rows, found {len(y)}")
    part = re.search(r"__map(\d+)of(\d+)$", Path(path).stem, re.IGNORECASE)
    return Export(
        metadata["MAP"], address, rows, cols, metadata["UNIT"],
        metadata["DRV"], metadata.get("PROJ", ""),
        Axis(name=x_label.strip(), values=tuple(_number(v) for v in x)),
        Axis(name=y_label.strip(), values=tuple(y)), tuple(values),
        f"part {part[1]} of {part[2]}" if part else "",
    )


# Candidate order and 0.05 maximum engineering-unit error follow the
# reference export reader. Only the exact exported file address is tested.
_ENCODINGS = (
    ("u16", "big", ">H"), ("i16", "big", ">h"), ("u16", "little", "<H"),
    ("u8", "little", "B"), ("i8", "little", "b"), ("i16", "little", "<h"),
)


def _fit(raw, values):
    mean = sum(raw) / len(raw)
    variance = sum((x - mean) ** 2 for x in raw)
    if not variance:
        return None
    ratios = sorted(v / x for x, v in zip(raw, values) if x)
    fits = [(ratios[len(ratios) // 2], 0.0)]
    mean_value = sum(values) / len(values)
    factor = sum((x - mean) * (v - mean_value) for x, v in zip(raw, values)) / variance
    fits.append((factor, mean_value - mean * factor))
    best = None
    for factor, bias in fits:
        if not factor or not math.isfinite(factor) or not math.isfinite(bias):
            continue
        error = max(abs(v - (x * factor + bias)) for x, v in zip(raw, values))
        if error <= 0.05 and (best is None or error + 1e-12 < best[0]):
            best = error, factor, bias
    return best


def to_map(export, image, default_dtype, default_endian):
    if export.address < 0 or export.address >= len(image):
        raise ValueError(f"ECM table offset 0x{export.address:X} is outside the image")
    count = export.rows * export.cols
    best, error = None, float("inf")
    # A two-parameter fit cannot establish the storage of a single constant
    # or a two-level signal. Preserve the exported geometry and explicit user
    # defaults in that case, without presenting raw values as physical units.
    if len(set(export.values)) >= 3:
        orders = [(False, export.values)]
        if export.rows > 1 and export.cols > 1:
            orders.append((True, tuple(
                export.values[row * export.cols + col]
                for col in range(export.cols) for row in range(export.rows)
            )))
        for dtype, endian, code in _ENCODINGS:
            width = struct.calcsize(code)
            end = export.address + count * width
            if end > len(image):
                continue
            data = memoryview(image)[export.address:end]
            raw = tuple(v for v, in struct.iter_unpack(code, data))
            for column_major, ordered in orders:
                fit = _fit(raw, ordered)
                if fit and fit[0] + 1e-12 < error:
                    error, factor, bias = fit
                    best = dtype, endian, column_major, factor, bias
    description = ["ECM Titanium", export.project, export.driver, export.part]
    warning = ""
    if best is None:
        dtype, endian, column_major, factor, bias = default_dtype, default_endian, False, 1.0, 0.0
        warning = (f"ECM table encoding and conversion unverified. Using {dtype} {endian}-endian "
                   "raw cells at the exported file offset.")
        description.extend([f"Exported unit {export.unit}" if export.unit else "", warning])
        unit = ""
    else:
        dtype, endian, column_major, factor, bias = best
        description.append(f"Inferred encoding and conversion from {count} exported cells, maximum residual {error:.6g}.")
        unit = export.unit
    definition = MapDef(
        export.name, export.address, rows=export.rows, cols=export.cols,
        dtype=dtype, endian=endian, factor=factor, bias=bias, unit=unit,
        column_major=column_major, x=export.x, y=export.y,
        description=" · ".join(s for s in description if s),
    )
    return definition, warning
