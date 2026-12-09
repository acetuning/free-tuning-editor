"""Read numeric XML XDF constants and tables with linear cell conversions."""

from __future__ import annotations

import ast
import math
import operator

from ..maps import Axis, MapDef
from .winols import number


def _affine(node):
    if isinstance(node, ast.Name) and node.id.upper() == "X":
        return 1, 0
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return 0, float(node.value)
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
        a, b = _affine(node.operand)
        return (-a, -b) if isinstance(node.op, ast.USub) else (a, b)
    if isinstance(node, ast.BinOp):
        a, b = _affine(node.left)
        c, d = _affine(node.right)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            op = operator.add if isinstance(node.op, ast.Add) else operator.sub
            return op(a, c), op(b, d)
        if isinstance(node.op, ast.Mult) and not (a and c):
            return a * d + b * c, b * d
        if isinstance(node.op, ast.Div) and not c and d:
            return a / d, b / d
    raise ValueError("nonlinear or external XDF equation")


def _scale(element):
    equations = element.findall("MATH")
    if len(equations) > 1:
        raise ValueError("per-cell XDF equations")
    if not equations:
        return 1, 0
    entry = equations[0]
    if "col" in entry.attrib or "row" in entry.attrib:
        raise ValueError("per-cell XDF equation")
    for var in entry.findall("VAR"):
        if var.get("id", "X").upper() != "X" or var.get("type") not in (None, "0"):
            raise ValueError("externally bound XDF variable")
    try:
        result = _affine(
            ast.parse(entry.get("equation", "X").strip(), mode="eval").body
        )
    except SyntaxError as exc:
        raise ValueError("invalid XDF equation") from exc
    if not result[0] or not all(math.isfinite(v) for v in result):
        raise ValueError("non-invertible XDF equation")
    return result


def _storage(embedded, defaults):
    bits = number(
        embedded.get("mmedelementsizebits", defaults.get("datasizeinbits", "8"))
    )
    if "mmedtypeflags" in embedded.attrib:
        flags = number(embedded.get("mmedtypeflags"))
    else:
        flags = (
            int(defaults.get("signed", 0))
            | int(defaults.get("lsbfirst", 0)) * 2
            | int(defaults.get("float", 0)) * 0x10000
        )
    if flags & ~0x10007 or bits not in (8, 16, 32, 64):
        raise ValueError("unsupported XDF type flags or bit width")
    dtype = ("f" if flags & 0x10000 else "i" if flags & 1 else "u") + str(bits)
    if dtype in {"f8", "f16"}:
        raise ValueError(f"unsupported {dtype}")
    if number(embedded.get("mmedbitoffset", "0")):
        raise ValueError("bit-packed XDF field")
    return dtype, "little" if flags & 2 else "big", bool(flags & 4)


def _axis(el, count, delta, defaults):
    if el is None:
        return Axis()
    label = el.findtext("units", "")
    labels = el.findall("LABEL")
    if labels:
        vals = {number(v.attrib["index"]): float(v.attrib["value"]) for v in labels}
        if set(vals) != set(range(count)):
            raise ValueError("incomplete XDF axis labels")
        return Axis(unit=label, values=tuple(vals[i] for i in range(count)))
    data = el.find("EMBEDDEDDATA")
    if data is None or data.get("mmedaddress") is None:
        tag = el.find("embedinfo")
        if tag is not None and tag.get("type") not in (None, "0", "1"):
            raise ValueError("linked XDF axis requires a resolved address")
        return Axis(unit=label)
    dtype, endian, _ = _storage(data, defaults)
    stride_bits = number(data.get("mmedmajorstridebits", "0")) or number(
        data.get("mmedminorstridebits", "0")
    )
    if stride_bits < 0 or stride_bits % 8:
        raise ValueError("unaligned/reversed XDF axis")
    factor, bias = _scale(el)
    return Axis(
        unit=label,
        values=(),
        offset=number(data.get("mmedaddress")) + delta,
        dtype=dtype,
        endian=endian,
        factor=factor,
        bias=bias,
        stride=stride_bits // 8,
    )


def to_map(el, delta, defaults):
    title = el.findtext("title", "").strip()
    if el.tag == "XDFCONSTANT":
        value = el
        x = y = None
    elif el.tag == "XDFTABLE":
        axes = {a.get("id"): a for a in el.findall("XDFAXIS")}
        x, y, value = (axes.get(k) for k in ("x", "y", "z"))
        if value is None:
            raise ValueError("XDF table missing Z values")
    else:
        raise ValueError(f"unsupported {el.tag} entry")
    data = value.find("EMBEDDEDDATA")
    if data is None or data.get("mmedaddress") is None:
        raise ValueError("XDF field has no embedded address")
    offset = number(data.get("mmedaddress")) + delta
    rows = number(
        data.get("mmedrowcount")
        or (y.findtext("indexcount") if y is not None else "1")
        or "1"
    )
    cols = number(
        data.get("mmedcolcount")
        or (x.findtext("indexcount") if x is not None else "1")
        or "1"
    )
    for dim, count in [(x, cols), (y, rows)]:
        if (
            dim is not None
            and dim.findtext("indexcount")
            and int(dim.findtext("indexcount")) != count
        ):
            raise ValueError("axis length differs from XDF field dimensions")
    dtype, endian, cm = _storage(data, defaults)
    bits = int(dtype[1:])
    minor = number(data.get("mmedminorstridebits", "0"))
    major = number(data.get("mmedmajorstridebits", "0"))
    if minor not in (0, bits) or major < 0 or major % 8:
        raise ValueError("unaligned, interleaved or reversed XDF field")
    factor, bias = _scale(value)
    return MapDef(
        title or f"Map 0x{offset:X}",
        offset,
        rows=rows,
        cols=cols,
        dtype=dtype,
        endian=endian,
        factor=factor,
        bias=bias,
        unit=value.findtext("units", ""),
        description=el.findtext("description", ""),
        row_stride=major // 8,
        column_major=cm,
        x=_axis(x, cols, delta, defaults),
        y=_axis(y, rows, delta, defaults),
    )
