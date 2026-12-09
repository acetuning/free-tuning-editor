"""Translate the native ASAP2 reader's records into editable map geometry."""

from __future__ import annotations

import math

from ..maps import Axis, MapDef

TYPES = {
    "UBYTE": "u8",
    "SBYTE": "i8",
    "UWORD": "u16",
    "SWORD": "i16",
    "ULONG": "u32",
    "SLONG": "i32",
    "A_UINT64": "u64",
    "A_INT64": "i64",
    "FLOAT32_IEEE": "f32",
    "FLOAT64_IEEE": "f64",
}
ORDERS = {
    "MSB_FIRST": "big",
    "BIG_ENDIAN": "big",
    "MSB_LAST": "little",
    "LITTLE_ENDIAN": "little",
}


def _lookup(items, key, label):
    if key not in items:
        raise ValueError(f"{label} {key!r} is missing or unsupported")
    return items[key]


def _order(module, *values):
    key = next((v for v in values if v), module["order"] or "MSB_LAST")
    return _lookup(ORDERS, key, "byte order")


def _scale(module, name, unit):
    if name == "NO_COMPU_METHOD":
        return 1.0, 0.0, unit or ""
    conversion = _lookup(module["conversions"], name, "conversion")
    kind = conversion["kind"]
    if kind == "IDENTICAL":
        factor, bias = 1.0, 0.0
    elif kind == "LINEAR" and conversion["linear"]:
        factor, bias = conversion["linear"]
    elif kind == "RAT_FUNC" and conversion["rational"]:
        a, b, c, d, e, f = conversion["rational"]
        if a or d or e or not b or not f:
            raise ValueError(f"non-linear RAT_FUNC {name}")
        # ASAP2 rational functions map physical -> internal; invert for display.
        factor, bias = f / b, -c / b
    else:
        raise ValueError(f"unsupported conversion {name} ({kind})")
    if not factor or not math.isfinite(factor) or not math.isfinite(bias):
        raise ValueError(f"non-invertible conversion {name}")
    return factor, bias, unit or conversion["unit"]


def _fixed(axis):
    if axis["fixed_list"] is not None:
        return axis["fixed_list"]
    if axis["fixed_step"] is not None:
        start, step, count = axis["fixed_step"]
    elif axis["fixed_power"] is not None:
        start, power, count = axis["fixed_power"]
        step = 2**power
    else:
        raise ValueError(
            "fixed axis missing FIX_AXIS_PAR, FIX_AXIS_PAR_DIST or FIX_AXIS_PAR_LIST"
        )
    return [start + n * step for n in range(count)]


def _record(module, name, address, image, base, maxima, counts, order):
    """Walk in ascending declared position, aligning each actual ECU address."""
    layout = _lookup(module["layouts"], name, "record layout")
    if layout["unsupported"]:
        raise ValueError(f"unsupported record layout fields in {name}")
    cursor = address
    if not 0 <= cursor - base < len(image):
        raise ValueError(f"ECU address 0x{address:X} outside selected image/base")
    positions = {}
    seen = set()
    for key in ("x", "y"):
        n = layout[f"{key}_count"]
        if n is not None:
            if not 0 < n <= maxima[key]:
                raise ValueError(f"invalid fixed {key} count {n}")
            counts[key] = n
    for pos, field, tag, *flags in sorted(layout["fields"]):
        if pos in seen:
            raise ValueError(f"duplicate record position {pos}")
        seen.add(pos)
        dtype = _lookup(TYPES, tag, "storage type")
        width = int(dtype[1:]) // 8
        align_tag = {
            "SBYTE": "UBYTE",
            "SWORD": "UWORD",
            "SLONG": "ULONG",
            "A_INT64": "A_UINT64",
        }.get(tag, tag)
        alignment = (
            layout["alignment"].get(align_tag)
            or (module["alignment"] or {}).get(align_tag)
            or width
        )
        cursor += -cursor % alignment
        offset = cursor - base
        stored = maxima if layout["static"] else counts
        if field in ("nx", "ny"):
            if dtype.startswith("f") or offset < 0 or offset + width > len(image):
                raise ValueError("invalid or out-of-range stored axis count")
            axis_name = field[1]
            n = int.from_bytes(
                image[offset : offset + width], order, signed=dtype.startswith("i")
            )
            if not 0 < n <= maxima[axis_name]:
                raise ValueError(
                    f"stored {axis_name} count {n} exceeds allowed range 1..{maxima[axis_name]}"
                )
            # A count declared after its dependent data cannot set its start address.
            if (axis_name in positions or "value" in positions) and counts[
                axis_name
            ] != n:
                raise ValueError("axis count follows variable-size data")
            counts[axis_name] = n
            size = width
        elif field == "reserved":
            size = width
        else:
            mode, addressing = flags
            if addressing != "DIRECT":
                raise ValueError(f"unsupported indirect {addressing} storage")
            if field == "value":
                if mode not in ("ROW_DIR", "COLUMN_DIR"):
                    raise ValueError(f"unsupported {mode} indexing")
                total = stored["x"] * stored["y"]
            else:
                if mode != "INDEX_INCR":
                    raise ValueError(f"unsupported {mode} axis storage")
                total = stored[field]
            size = width * total
            positions[field] = (offset, dtype, mode)
        if offset < 0 or offset + size > len(image):
            raise ValueError(f"{field} at 0x{cursor:X} exceeds the selected image")
        cursor += size
    return positions, layout["static"]


def to_map(module, c, image, base):
    kind = c["kind"]
    if c["unsupported"] or kind not in {"VALUE", "VAL_BLK", "CURVE", "MAP"}:
        raise ValueError(
            f"unsupported characteristic type, bit field or address extension ({kind})"
        )
    maxima = {"x": 1, "y": 1}
    counts = dict(maxima)
    dims = c["matrix"] or ([c["number"]] if c["number"] else [])
    if any(n != 1 for n in dims[2:]) or any(n <= 0 for n in dims):
        raise ValueError("unsupported MATRIX_DIM")
    if len(c["axes"]) != {"CURVE": 1, "MAP": 2}.get(kind, 0):
        raise ValueError(f"incomplete {kind} axis descriptions")
    axes = {}
    for key, desc in zip(("x", "y"), c["axes"]):
        n = desc["max"]
        attribute = desc["kind"]
        factor, bias, unit = _scale(module, desc["conversion"], desc["unit"])
        axis_name = desc["name"] if desc["name"] != "NO_INPUT_QUANTITY" else key.upper()
        axis = Axis(name=axis_name, unit=unit, factor=factor, bias=bias)
        if attribute == "FIX_AXIS":
            vals = _fixed(desc)
            if not 0 < len(vals) <= n:
                raise ValueError("fixed axis exceeds its descriptor")
            n = len(vals)
            axis = Axis(
                name=axis_name, unit=unit, values=tuple(v * factor + bias for v in vals)
            )
        elif attribute == "COM_AXIS":
            ref = _lookup(module["axes"], desc["ref"], "axis-points reference")
            if (
                ref["extension"]
                or (desc["deposit"] or ref["deposit"] or module["deposit"])
                == "DIFFERENCE"
            ):
                raise ValueError("extended or difference-encoded shared axis")
            external_max = {"x": ref["max"], "y": 1}
            external_counts = external_max.copy()
            axis_order = _order(module, desc["order"], ref["order"])
            positions, _ = _record(
                module,
                ref["layout"],
                ref["address"],
                image,
                base,
                external_max,
                external_counts,
                axis_order,
            )
            pos, dtype, _ = _lookup(positions, "x", "external AXIS_PTS_X")
            n = external_counts["x"]
            if n > desc["max"]:
                raise ValueError("shared axis exceeds its descriptor")
            axis = Axis(
                name=axis_name,
                unit=unit or ref["unit"] or "",
                offset=pos,
                dtype=dtype,
                endian=axis_order,
                factor=factor,
                bias=bias,
            )
        elif attribute != "STD_AXIS":
            raise ValueError(f"unsupported {attribute} axis")
        elif (desc["deposit"] or module["deposit"]) == "DIFFERENCE":
            raise ValueError("difference-encoded standard axis")
        maxima[key] = desc["max"]
        counts[key] = n
        axes[key] = axis
    if kind == "VAL_BLK":
        if not dims:
            raise ValueError("VAL_BLK missing MATRIX_DIM or NUMBER")
        for key, n in zip(("x", "y"), dims):
            maxima[key] = counts[key] = n
    endian = _order(module, c["order"])
    positions, static = _record(
        module, c["layout"], c["address"], image, base, maxima, counts, endian
    )
    for key, desc in zip(("x", "y"), c["axes"]):
        if desc["kind"] == "STD_AXIS":
            pos, typ, _ = _lookup(positions, key, f"inline AXIS_PTS_{key.upper()}")
            axis = axes[key]
            axes[key] = Axis(
                name=axis.name,
                unit=axis.unit,
                offset=pos,
                dtype=typ,
                endian=_order(module, desc["order"]),
                factor=axis.factor,
                bias=axis.bias,
            )
        elif key in positions:
            raise ValueError("external/fixed axis also stored inline")
        elif axes[key].values and len(axes[key].values) != counts[key]:
            raise ValueError("fixed axis count conflicts with record")
    offset, dtype, mode = _lookup(positions, "value", "FNC_VALUES")
    col_major = mode == "COLUMN_DIR"
    primary = "y" if col_major else "x"
    stride = (
        maxima[primary] * (int(dtype[1:]) // 8)
        if static and maxima[primary] != counts[primary]
        else 0
    )
    factor, bias, unit = _scale(module, c["conversion"], c["unit"])
    return MapDef(
        c["name"],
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
        row_stride=stride,
        column_major=col_major,
        description=c["description"],
    )
