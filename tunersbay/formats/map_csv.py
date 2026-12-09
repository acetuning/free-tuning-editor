"""Read definition CSVs with per-row diagnostics and project-relative addresses."""

import csv
import io
import re

from . import ecm_csv, winols
from ..maps import MapDef


_COMPACT_FIELDS = {
    "address": "address", "adresse": "address", "adres": "address",
    "name": "name", "nom": "name", "nazwa": "name",
    "size": "size", "grösse": "size", "groesse": "size",
    "taille": "size", "rozmiar": "size",
    "id": "id", "idname": "id", "comment": "comment", "kommentar": "comment",
    "commentaire": "comment", "komentarz": "comment",
}


def _compact(row, dtype, endian):
    offset = winols.number(row["address"])
    size = (row["size"] or "").strip()
    name = row.get("name") or row.get("id") or f"Map 0x{offset:X}"
    if not size and not offset and name.strip().casefold() == "hexdump":
        return None
    shape = re.fullmatch(r"(\d+)\s*[xX×]\s*(\d+)", size)
    if not shape:
        raise ValueError(f"Expected columns × rows in Size, found {size!r}")
    cols, rows = map(int, shape.groups())
    notes = [part.strip() for part in (row.get("id"), row.get("comment")) if part]
    return MapDef(
        name, offset, rows=rows, cols=cols, dtype=dtype, endian=endian,
        description=" · ".join(notes),
    )


def read(text, path, image, base, dtype, endian, reference=None):
    maps, warnings = [], []
    text = text.lstrip("\ufeff\r\n")
    first = text.splitlines()[0] if text.strip() else ""
    if (
        first.strip().casefold() == "ecm titanium exported map"
        or re.match(r"^(PROJ|DRV|MAP)\s*:", first, re.IGNORECASE)
    ):
        export = ecm_csv.parse(text, path)
        item, warning = ecm_csv.to_map(export, image if reference is None else reference, dtype, endian)
        item.validate(len(image))
        return [item], [warning] if warning else []

    if first.lower().startswith("sep=") and len(first) == 5:
        delimiter = first[4]
        text = re.split(r"\r\n|\n|\r", text, maxsplit=1)[-1]
    else:
        delimiter = max(";\t,", key=first.count)
    reader = csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    fields = [k.strip().casefold() for k in reader.fieldnames or []]
    extended = bool({"fieldvalues.startaddr", "fieldvalues.startaddr.cpu"}.intersection(fields))
    if not extended:
        fields = [_COMPACT_FIELDS.get(k, k) for k in fields]
        if not {"address", "size"}.issubset(fields):
            raise ValueError("Expected a WinOLS map list with Address and Size or Fieldvalues.StartAddr, or an ECM Titanium matrix")
        warnings.append(
            f"Compact WinOLS list provides map positions and shapes. Using selected {dtype} "
            f"{endian}-endian raw cells, row-major order and index axes."
        )
    reader.fieldnames = fields
    for row in reader:
        try:
            if None in row:
                raise ValueError("Row has more fields than the CSV header")
            item = winols.to_map(row, base) if extended else _compact(row, dtype, endian)
            if item is not None:
                item.validate(len(image))
                maps.append(item)
        except (ValueError, KeyError, TypeError, IndexError, OverflowError) as exc:
            warnings.append(f"Row {reader.line_num}: {exc}")
    return maps, warnings
