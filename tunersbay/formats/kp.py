"""Adapt xdfkit's decoded WinOLS KP records to binary-backed editor maps."""

from __future__ import annotations

import json
import os
import subprocess
from itertools import accumulate
from pathlib import Path

from ..maps import CODECS, Axis, MapDef


def executable():
    return (
        Path(__file__).resolve().parents[1]
        / "bin"
        / ("xdfkit.exe" if os.name == "nt" else "xdfkit")
    )


def read(path):
    helper = executable()
    if not helper.is_file():
        raise FileNotFoundError(
            "Full KP reader missing. Install it with python scripts/build_kp.py"
        )
    run = subprocess.run(
        [str(helper), "-f", "json", str(path.resolve())],
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if run.returncode:
        raise ValueError(
            run.stderr.decode("utf-8", "replace").strip() or "Unsupported KP layout"
        )
    model = json.loads(run.stdout)
    if (
        model.get("schema") != "xdfkit-model/1"
        or model.get("provenance", {}).get("format") != "kp"
    ):
        raise ValueError("Expected a WinOLS KP map pack")
    return model["objects"] or []


def _encoding(data):
    prefix = "f" if data.get("float") else "i" if data.get("signed") else "u"
    bits = data["bits"]
    dtype = f"{prefix}{bits}"
    order = "little" if bits == 8 else data["endian"]
    if (dtype, order) not in CODECS:
        raise ValueError(f"Unknown KP storage: {dtype} {order}")
    return dtype, order


def _scale(value):
    conversion = value["conversion"]
    return {
        "factor": conversion["factor"],
        "bias": conversion["offset"],
        "reciprocal": bool(conversion.get("reciprocal")),
    }


def _axis(row, count, image, notices):
    if not row:
        return Axis()
    value = row["value"]
    info = {"name": value.get("description", ""), "unit": value.get("units", "")}
    source = row["source"]
    if row.get("backwards"):
        notices.add(
            "The KP reverse-display flag is set. Axes and cells are shown together in storage order."
        )
    if source == "ordinal":
        return Axis(**info)
    if source == "editable":
        values = row.get("values", [])
        if len(values) != count:
            raise ValueError(
                f"Editable KP axis needs {count} numeric labels, found {len(values)}"
            )
        return Axis(**info, values=tuple(values))
    if source != "image":
        raise ValueError(f"Unsupported KP axis source {source!r}")
    dtype, endian = _encoding(row["data"])
    scale = _scale(value)
    offset = int(row["address"], 16)
    axis = Axis(**info, offset=offset, dtype=dtype, endian=endian, **scale)
    axis.validate(count, len(image))
    storage = row["stored"]
    if storage == "absolute":
        return axis
    codec = CODECS[dtype, endian]
    raw = [codec.unpack_from(image, offset + i * codec.size)[0] for i in range(count)]
    if storage == "add":
        raw = accumulate(raw)
    elif storage == "subtract" and not dtype.startswith("f"):
        top = 1 << (8 * codec.size)
        raw = reversed([top - total for total in accumulate(reversed(raw))])
    elif storage == "backwards":
        raw = reversed(raw)
    else:
        raise ValueError(f"Unsupported KP axis storage {storage!r} for {dtype}")
    notices.add(
        "Cumulative and reversed-storage KP axes are imported as fixed breakpoints from this image."
    )
    return Axis(**info, values=tuple(axis.physical(v) for v in raw))


def to_map(row, image, notices):
    dtype, order = _encoding(row["data"])
    value = row["value"]
    view = row.get("view", {})
    if view.get("difference") or view.get("percent"):
        raise ValueError("KP difference and percent views require a comparison image")
    scale = {} if view.get("original") else _scale(value)
    offset = int(row["address"], 16)
    identifier = row.get("id", "")
    long_name = row.get("description", "")
    details = [
        s for s in (identifier if long_name else "", row.get("comment", "")) if s
    ]
    return MapDef(
        long_name or identifier or f"Map 0x{offset:X}",
        offset,
        rows=row["rows"],
        cols=row["cols"],
        dtype=dtype,
        endian=order,
        **scale,
        unit=value.get("units", ""),
        column_major=row.get("inverse", False),
        description="\n".join(details),
        x=_axis(row.get("x"), row["cols"], image, notices),
        y=_axis(row.get("y"), row["rows"], image, notices),
    )
