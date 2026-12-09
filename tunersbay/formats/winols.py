"""WinOLS CSV/JSON exported map properties, projected onto the open image."""

from __future__ import annotations

import re

from ..maps import Axis, MapDef

ENCODINGS = {
    "ebyte": ("u8", "little"),
    "elohi": ("u16", "little"),
    "ehilo": ("u16", "big"),
    "elohilohi": ("u32", "little"),
    "ehilohilo": ("u32", "big"),
    "efloatlohi": ("f32", "little"),
    "efloathilo": ("f32", "big"),
}


def number(value):
    s = str(value).strip().rstrip(";")
    if s.startswith("$"):
        return int(s[1:], 16)
    return int(s, 16 if s.lower().startswith("0x") else 10)


def _encoding(tag, signed):
    fmt = ENCODINGS.get(str(tag).lower())
    if not fmt:
        raise ValueError(f"unsupported or missing DataOrg {tag!r}")
    dtype, endian = fmt
    return (dtype.replace("u", "i") if signed else dtype), endian


def _flag(row, k):
    return str(row.get(k, "")).lower().strip() in {"1", "true", "on", "yes", "-1"}


def _address(row, field, base):
    if row.get(field) not in (None, ""):
        return number(row[field])  # project-relative byte address
    if row.get(field + ".cpu") not in (None, ""):
        return number(row[field + ".cpu"]) - base
    return None


def _scale(row, prefix, reciprocal):
    def coefficient(name, default):
        value = row.get(prefix + name)
        return float(str(default if value in ("", None) else value).replace(",", "."))

    factor = coefficient("factor", 1)
    bias = coefficient("offset", 0)
    preoffset = coefficient("preoffset", 0)
    if reciprocal:
        return {
            "factor": factor,
            "bias": bias,
            "reciprocal": True,
            "reciprocal_shift": preoffset,
        }
    return {"factor": factor, "bias": bias + factor * preoffset}


def _axis(row, p, count, base):
    addr = _address(row, p + "dataaddr", base)
    source = str(row.get(p + "datasrc", "")).lower().strip()
    name = str(row.get(p + "name", "") or "")
    unit = str(row.get(p + "unit", "") or "")
    if source == "edatasrcnone":
        return Axis(name=name, unit=unit)
    if _flag(row, p + "bbackwards"):
        raise ValueError(f"unsupported reversed {p.rstrip('.')} axis")
    if source not in {"", "erom", "euserdef"}:
        raise ValueError(f"unsupported axis source {source}")
    if source == "euserdef" or (addr is None and row.get(p + "values")):
        vals = row.get(p + "values")
        if isinstance(vals, str):
            vals = re.split(r"[;\s]+", vals.strip())
        if not vals or len(vals) != count:
            raise ValueError(f"{p}values must contain {count} numeric labels")
        return Axis(
            name=name,
            unit=unit,
            values=tuple(float(str(v).replace(",", ".")) for v in vals),
        )
    if addr is None:
        if source == "erom":
            raise ValueError(f"missing {p}DataAddr for EEPROM axis")
        return Axis(name=name, unit=unit)
    dtype, endian = _encoding(row.get(p + "dataorg"), _flag(row, p + "bsigned"))
    scale = _scale(row, p, _flag(row, p + "breciprocal"))
    skip = number(row.get(p + "skipbytes") or 0)
    if skip < 0:
        raise ValueError("negative axis SkipBytes")
    return Axis(
        name=name,
        unit=unit,
        offset=addr,
        dtype=dtype,
        endian=endian,
        **scale,
        stride=int(dtype[1:]) // 8 + skip if skip else 0,
    )


def to_map(record, base):
    row = {str(k).strip().lower(): v for k, v in record.items()}
    for key in ("bdelta", "bpercent"):
        if _flag(row, key):
            raise ValueError(f"unsupported {key} value layout")
    if number(row.get("skipbytes") or 0):
        raise ValueError("noncontiguous field cells (SkipBytes)")
    kind = str(row.get("type") or "").lower()
    if kind not in {"", "eeinzel", "eeindim", "ezweidim", "ezweiinv"}:
        raise ValueError(f"unknown map type {kind}")
    dtype, endian = _encoding(row.get("dataorg"), _flag(row, "bsigned"))
    offset = _address(row, "fieldvalues.startaddr", base)
    if offset is None:
        raise ValueError("missing Fieldvalues.StartAddr")
    rows = number(row.get("rows") or 1)
    cols = number(row.get("columns") or 1)
    scale = (
        {}
        if _flag(row, "boriginal")
        else _scale(row, "fieldvalues.", _flag(row, "breciprocal"))
    )
    cm = kind == "ezweiinv"
    line_skip = number(row.get("lineskipbytes") or 0)
    if line_skip < 0:
        raise ValueError("negative LineSkipBytes")
    return MapDef(
        str(row.get("name") or row.get("idname") or f"Map 0x{offset:X}"),
        offset,
        rows=rows,
        cols=cols,
        dtype=dtype,
        endian=endian,
        **scale,
        unit=str(row.get("fieldvalues.unit") or ""),
        column_major=cm,
        row_stride=(rows if cm else cols) * (int(dtype[1:]) // 8) + line_skip
        if line_skip
        else 0,
        x=_axis(row, "axisx.", cols, base),
        y=_axis(row, "axisy.", rows, base),
        description=str(row.get("comment") or row.get("foldername") or ""),
    )
