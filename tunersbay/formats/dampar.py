"""DAMPAR_03 SPZ calibration records, REG conversions and SRC axis names."""

from __future__ import annotations

import re

from . import asap2
from ..maps import Axis, MapDef

_MARKER = re.compile(r"^\s*(?:(\d+)\s*,\s*)?/([A-Z]+)\s*,(.*)$")
TAGS = {1: "UBYTE", -1: "SBYTE", 2: "UWORD", -2: "SWORD", 4: "ULONG", -4: "SLONG"}


def _split(text):
    """Split comma fields, keeping commas inside nested brace-quoted strings."""
    fields = []
    start = depth = 0
    for i, char in enumerate(text):
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
        elif char == "," and not depth:
            fields.append(text[start:i].strip())
            start = i + 1
    fields.append(text[start:].strip().rstrip(";").strip())
    return fields


def _unbrace(text):
    return text[1:-1].strip() if text.startswith("{") and text.endswith("}") else text


def _address(text):
    s = text.strip().rstrip("hH;")
    return int(s[1:], 16) if s.startswith("$") else int(s, 0)


def _records(text):
    previous = None
    content = ""
    for line in text.splitlines():
        m = _MARKER.match(line)
        if m:
            if previous:
                yield (*previous, _split(content))
            previous = (int(m[1]) if m[1] else None, m[2])
            content = m[3]
        elif (
            previous
            and previous[1] in {"SPZ", "REG", "REP"}
            and line.strip()
            and not content.rstrip().endswith(";")
        ):
            content += ("" if content.rstrip().endswith(",") else ",") + line.strip()
    if previous:
        yield (*previous, _split(content))


def parse(text):
    if "DAMPAR_03" not in text[:4096].upper():
        raise ValueError("Unsupported DAMOS text variant (expected DAMPAR_03 or ASAP2)")
    header, conversions, sources, records = {}, {}, {}, []
    current = None
    reg = None
    for index, tag, fields in _records(text):
        if tag == "SPZ" and index is not None:
            current = {"head": fields}
            records.append(current)
        elif tag in ("SPW", "SPX", "SPY", "FKX", "FKY", "ABL") and current is not None:
            current[tag] = fields
            if tag == "ABL":
                current = None
        elif tag == "REG" and index is not None:
            reg = (index, fields)
        elif tag == "REP" and reg is not None:
            conversions[reg[0]] = (reg[1], fields)
            reg = None
        elif tag == "SRC" and index is not None and fields:
            sources[index] = _unbrace(fields[0])
        elif not records and tag in {"PBA", "ABL", "DAB", "UP", "SGB", "PRO"}:
            header[tag] = _unbrace(fields[0])
    return header, conversions, sources, records


def _encoding(fields, conversions):
    ident, rawtype = int(fields[0]), int(fields[1])
    tag = asap2._lookup(TAGS, rawtype, "DAMPAR cell type")
    if ident == 0:
        return tag, 1.0, 0.0, ""
    reg, coeffs = asap2._lookup(conversions, ident, "DAMPAR conversion")
    if len(reg) < 6 or reg[2] != "6" or len(coeffs) != 6:
        raise ValueError(f"unsupported conversion /REG {ident}")
    a, b, c, d, e, f = map(float, coeffs)
    if not a or not d or c or e or f:
        raise ValueError(f"non-linear conversion /REG {ident}")
    return tag, d / a, -b / a, _unbrace(reg[4])


def to_map(record, header, conversions, sources, image, base, endian):
    head = record["head"]
    if len(head) < 5:
        raise ValueError("incomplete /SPZ address")
    name, description, kind = _unbrace(head[0]), _unbrace(head[1]), int(head[2])
    start = _address(head[4]) + _address(header.get("PBA", "0"))
    tag, factor, bias, unit = _encoding(record["SPW"], conversions)
    abl = int(record["ABL"][0])
    if kind == 1 and abl == 0:
        return MapDef(
            name,
            start - base,
            dtype=asap2.TYPES[tag],
            endian=endian,
            factor=factor,
            bias=bias,
            unit=unit,
            description=description,
        )
    edc = (
        header.get("PRO", "").upper() == "EDC15C"
        and header.get("ABL") == "2"
        and header.get("DAB") == "4"
    )
    me7 = (
        header.get("SGB", "").upper().startswith("ME7")
        and header.get("ABL") == "3"
        and header.get("DAB") == "8"
    )
    if kind not in (2, 3) or not (
        (edc and abl == 2) or (me7 and (abl == 2 or (abl == 602 and kind == 2)))
    ):
        raise ValueError(f"unsupported DAMPAR storage layout (SPZ {kind}, ABL {abl})")
    maxima = {"x": 1, "y": 1}
    axis_data = {}
    fields = []
    keys = ("x",) if kind == 2 else ("x", "y")
    for key in keys:
        cap = key.upper()
        sp = record["SP" + cap]
        maxima[key] = int(record["FK" + cap][0])
        if not 0 < maxima[key] <= 65535:
            raise ValueError(f"invalid /FK{cap} count")
        typ, slope, add, u = _encoding(sp, conversions)
        axis_data[key] = (typ, slope, add, u, sources.get(int(sp[4]), cap))
        if edc:
            fields.append(("reserved", "UWORD"))
        count_type = "UWORD" if edc or abl == 602 else "UBYTE"
        fields.append(("n" + key, count_type))
        if edc:
            fields.append((key, typ, "INDEX_INCR", "DIRECT"))
    if me7:
        fields.extend((key, axis_data[key][0], "INDEX_INCR", "DIRECT") for key in keys)
    fields.append(("value", tag, "COLUMN_DIR", "DIRECT"))
    layout = {
        "fields": [(i, *f) for i, f in enumerate(fields)],
        "unsupported": False,
        "static": False,
        "alignment": {},
        "x_count": None,
        "y_count": None,
    }
    counts = dict(maxima)
    positions, _ = asap2._record(
        {"layouts": {"SPZ": layout}, "alignment": {}},
        "SPZ",
        start,
        image,
        base,
        maxima,
        counts,
        endian,
    )
    axes = {}
    for key in keys:
        _, slope, add, u, axis_name = axis_data[key]
        offset, dtype, _ = positions[key]
        axes[key] = Axis(
            name=axis_name,
            unit=u,
            offset=offset,
            dtype=dtype,
            endian=endian,
            factor=slope,
            bias=add,
        )
    offset, dtype, _ = positions["value"]
    return MapDef(
        name,
        offset,
        rows=counts["y"],
        cols=counts["x"],
        dtype=dtype,
        endian=endian,
        factor=factor,
        bias=bias,
        unit=unit,
        x=axes.get("x", Axis()),
        y=axes.get("y", Axis()),
        column_major=True,
        description=description,
    )
