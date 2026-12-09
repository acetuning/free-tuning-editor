"""Load calibration definitions without changing image bytes."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field
import json
import os
import re
from pathlib import Path
import subprocess
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree

from .detection import engine_path
from .formats import asap2, dampar, kp, map_csv, winols, xdf
from .maps import Axis, MapDef

FORMAT = "tunersbay.map-pack"
VERSION = 1


@dataclass
class ImportResult:
    maps: list[MapDef] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _native(kind, path):
    exe = engine_path()
    if not exe.is_file():
        raise FileNotFoundError(
            "Map engine missing. Build it with python scripts/build_engine.py"
        )
    run = subprocess.run(
        [str(exe), "definitions", kind, str(path)],
        capture_output=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if run.returncode:
        raise ValueError(
            run.stderr.decode("utf-8", "replace").strip()
            or f"Could not read {kind} definitions"
        )
    return json.loads(run.stdout)


def _text(data):
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin1")


def _binary(row, kind, base, dtype, endian):
    if kind == "ols":

        def encoding(record):
            width = record["width"] * 8
            code = record["code"]
            if code not in range(14):
                raise ValueError(f"unrecognized OLS encoding {code}")
            if code:
                order = "big" if code in {2, 4, 6, 10, 12} else "little"
                prefix = (
                    "f" if code in {6, 7, 12, 13} else "i" if record["signed"] else "u"
                )
            else:
                order, prefix = endian, dtype[0]
            if prefix == "f" and width not in (32, 64):
                raise ValueError(
                    f"{width}-bit field cannot use a floating-point encoding"
                )
            return f"{prefix}{width}", order

        def ols_axis(record, count):
            addr = record["address"]
            if count <= 1 or addr is None:
                return Axis(name=record["name"], unit=record["unit"])
            # OLS records store both segment-relative and absolute axis addresses.
            pos = addr - base if addr >= base else addr
            typ, order = encoding(record)
            return Axis(
                name=record["name"],
                unit=record["unit"],
                offset=pos,
                dtype=typ,
                endian=order,
                factor=record["factor"] or 1.0,
                bias=record["bias"],
            )

        typ, order = encoding(row)
        return MapDef(
            row["name"],
            row["address"] - base,
            rows=row["rows"],
            cols=row["cols"],
            dtype=typ,
            endian=order,
            factor=row["factor"],
            bias=row["bias"],
            column_major=True,
            unit=row["unit"],
            description=row["description"],
            x=ols_axis(row["x"], row["cols"]),
            y=ols_axis(row["y"], row["rows"]),
        )

    def axis(name):
        addr = row["axis_" + name]
        return Axis(
            name=name.upper(),
            offset=addr - base if addr else None,
            dtype=dtype,
            endian=endian,
        )

    return MapDef(
        row["name"],
        row["address"] - base,
        rows=row["rows"],
        cols=row["cols"],
        x=axis("x"),
        y=axis("y"),
        dtype=dtype,
        endian=endian,
    )


def load_definitions(
    path, image, base_address=0, *, default_dtype="u16", default_endian="little",
    original_image=None,
):
    path = Path(path)
    ext = path.suffix.lower()
    result = ImportResult()
    if not isinstance(base_address, int) or base_address < 0:
        raise ValueError("Image base must be an unsigned integer")
    if default_endian not in ("little", "big"):
        raise ValueError("Choose little or big byte order")

    def add(label, build, *args):
        try:
            item = build(*args)
            item.validate(len(image))
            result.maps.append(item)
        except (ValueError, KeyError, TypeError, IndexError, OverflowError) as exc:
            result.warnings.append(f"{label}: {exc}")

    if ext in {".kp", ".ols"}:
        kind = ext[1:]
        if kind == "kp":
            try:
                records = kp.read(path)
            except (ValueError, FileNotFoundError) as exc:
                result.warnings.append(f"Full KP decode unavailable: {exc}")
            else:
                notices = set()
                for row in records:
                    add(
                        row.get("description") or row.get("id") or "Map",
                        kp.to_map,
                        row,
                        image,
                        notices,
                    )
                result.warnings.extend(sorted(notices))
                if not records:
                    result.warnings.append("This KP pack contains no map records.")
                return result
        try:
            bundle = _native(kind, path)
        except ValueError as exc:
            if kind == "kp":
                raise ValueError(
                    f"{result.warnings[0]}. Geometry reader: {exc}"
                ) from exc
            raise
        base = base_address
        if kind == "ols":
            if base == 0 and bundle["base"]:
                base = bundle["base"]
                result.warnings.append(
                    f"Using project segment base 0x{base:X} as BIN offset zero."
                )
            result.warnings.append(
                f"OLS fields with unspecified storage use the selected {default_endian}-endian {default_dtype[0]} numeric type."
            )
        else:
            result.warnings.append(
                f"Geometry recovery only. Verify each location and dimension. Using selected {default_dtype} {default_endian}-endian raw cells and axes."
            )
        for row in bundle["maps"]:
            add(row["name"], _binary, row, kind, base, default_dtype, default_endian)
        if not bundle["maps"]:
            result.warnings.append(f"No supported {kind.upper()} map records found.")
    elif ext in {".a2l", ".asap2", ".dam", ".damos"}:
        with path.open("rb") as stream:
            header = stream.read(4096)
        if re.search(rb"(?im)^\s*/EPR\s*,[^\r\n]*DAMPAR_03", header):
            h, conv, sources, records = dampar.parse(_text(path.read_bytes()))
            result.warnings.append(
                f"DAMPAR uses the selected {default_endian} byte order. Verify against the matching binary."
            )
            for row in records:
                add(
                    row["head"][0],
                    dampar.to_map,
                    row,
                    h,
                    conv,
                    sources,
                    image,
                    base_address,
                    default_endian,
                )
        else:
            bundle = _native("a2l", path)
            result.warnings.extend(bundle["warnings"])
            for module in bundle["modules"]:
                for row in module["maps"]:
                    add(row["name"], asap2.to_map, module, row, image, base_address)
    elif ext == ".json":
        obj = json.loads(_text(path.read_bytes()))
        if not isinstance(obj, dict) or not isinstance(obj.get("maps"), list):
            raise ValueError("Expected a map pack or a WinOLS export with a maps array")
        if "format" in obj:
            if obj["format"] != FORMAT or obj.get("version") != VERSION:
                raise ValueError(
                    f"Unknown map pack format/version {obj.get('format')!r} {obj.get('version')!r}"
                )
            for idx, row in enumerate(obj["maps"], 1):
                add(f"Map {idx}", MapDef.from_dict, row)
        else:
            for idx, row in enumerate(obj["maps"], 1):
                if not isinstance(row, dict):
                    result.warnings.append(f"Map {idx}: expected a JSON object")
                    continue
                add(row.get("Name") or f"Map {idx}", winols.to_map, row, base_address)
    elif ext == ".csv":
        raw = path.read_bytes()
        try:
            text = _text(raw) if raw.startswith((b"\xff\xfe", b"\xfe\xff")) else raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = raw.decode("cp1252", "replace")
        try:
            maps, warnings = map_csv.read(
                text, path, image, base_address, default_dtype, default_endian, original_image,
            )
        except csv.Error as exc:
            raise ValueError(f"Malformed CSV: {exc}") from exc
        result.maps.extend(maps)
        result.warnings.extend(warnings)
    elif ext == ".xdf":
        try:
            root = ElementTree.parse(path).getroot()
        except ElementTree.ParseError as exc:
            raise ValueError(f"Expected an XML XDF file: {exc}") from exc
        if root.tag != "XDFFORMAT":
            raise ValueError("Expected XDFFORMAT XML")
        b = root.find("XDFHEADER/BASEOFFSET")
        shift = winols.number(b.get("offset", "0")) if b is not None else 0
        if b is not None and b.get("subtract") == "1":
            shift = -shift
        defaults = root.find("XDFHEADER/DEFAULTS")
        for el in root:
            if not el.tag.startswith("XDF") or el.tag == "XDFHEADER":
                continue
            add(
                el.findtext("title", el.tag),
                xdf.to_map,
                el,
                shift,
                defaults.attrib if defaults is not None else {},
            )
    else:
        raise ValueError(f"Unsupported map definition file type {ext!r}")
    if not result.maps and not result.warnings:
        result.warnings.append("The file contains no calibration definitions.")
    return result


def load_definition_files(paths, image, base_address=0, **options):
    """Combine file-level results without discarding other files after a bad export."""
    if isinstance(paths, (str, os.PathLike)):
        paths = [paths]
    result = ImportResult()
    for path in paths:
        try:
            one = load_definitions(path, image, base_address, **options)
        except (OSError, ValueError) as exc:
            result.warnings.append(f"{Path(path).name}: {exc}")
        else:
            result.maps.extend(one.maps)
            result.warnings.extend(f"{Path(path).name}: {w}" for w in one.warnings)
    return result


def save_definitions(path, maps):
    """Atomically export byte-offset definitions; original and modified bytes stay local."""
    path = Path(path)
    output = {"format": FORMAT, "version": VERSION, "maps": [m.to_dict() for m in maps]}
    text = json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    temp = None
    try:
        with NamedTemporaryFile(
            "w", dir=path.parent, encoding="utf-8", delete=False
        ) as handle:
            temp = Path(handle.name)
            handle.write(text)
        os.replace(temp, path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
