"""Local map definitions with exact, relocatable table and breakpoint signatures."""

import hashlib
import json
import sqlite3
import zlib
from collections import defaultdict
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths

from .maps import MapDef
from .reference_maps import _occurrences, _regions

DATABASE_ERRORS = (OSError, sqlite3.Error, ValueError, KeyError, TypeError, zlib.error)
DATABASE_FILENAME = "map-definitions.sqlite3"
DATABASE_FOLDER_KEY = "mapDatabase/folder"


def database_path():
    root = QSettings().value(DATABASE_FOLDER_KEY, "", type=str)
    if not root:
        root = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.AppLocalDataLocation
        )
    return Path(root) / DATABASE_FILENAME


def set_database_folder(folder):
    settings = QSettings()
    settings.setValue(DATABASE_FOLDER_KEY, str(Path(folder).resolve()))
    settings.sync()
    if settings.status() != settings.Status.NoError:
        raise OSError("Could not save the selected database folder")


@dataclass(frozen=True)
class Entry:
    rowid: int
    source: str
    digest: str
    definition: MapDef


class MapDatabase:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS definitions (
                    id INTEGER PRIMARY KEY, source TEXT NOT NULL, digest TEXT NOT NULL,
                    address INTEGER NOT NULL, rows INTEGER NOT NULL, cols INTEGER NOT NULL,
                    definition TEXT NOT NULL, UNIQUE(digest, address, rows, cols)
                );
                CREATE TABLE IF NOT EXISTS signatures (
                    entry INTEGER NOT NULL REFERENCES definitions(id), component TEXT NOT NULL,
                    payload BLOB NOT NULL, unique_in_source INTEGER NOT NULL,
                    PRIMARY KEY(entry, component)
                );
            """)

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def save(self, definition, original, source):
        definition.validate(len(original))
        digest = hashlib.sha256(original).hexdigest()
        signatures = []
        for key, part in _regions(definition).items():
            unique = len(_occurrences(original, original, part)) == 1
            signatures.append(
                (key, zlib.compress(original[part.start : part.end]), unique)
            )
        geometry = (digest, definition.offset, definition.rows, definition.cols)
        with closing(self.connect()) as db, db:
            db.execute(
                """
                INSERT INTO definitions(digest,address,rows,cols,source,definition) VALUES(?,?,?,?,?,?)
                ON CONFLICT(digest,address,rows,cols) DO UPDATE SET
                    source=excluded.source, definition=excluded.definition
                """,
                (
                    *geometry,
                    Path(source).name,
                    json.dumps(definition.to_dict(), ensure_ascii=False),
                ),
            )
            rowid = db.execute(
                "SELECT id FROM definitions WHERE digest=? AND address=? AND rows=? AND cols=?",
                geometry,
            ).fetchone()[0]
            db.execute("DELETE FROM signatures WHERE entry=?", (rowid,))
            db.executemany(
                "INSERT INTO signatures VALUES(?,?,?,?)",
                [(rowid, *s) for s in signatures],
            )
        return rowid

    def entries(self):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT id,source,digest,definition FROM definitions ORDER BY id DESC"
            )
            return [
                Entry(i, source, digest, MapDef.from_dict(json.loads(record)))
                for i, source, digest, record in rows
            ]

    def signatures(self, entry):
        with closing(self.connect()) as db:
            rows = db.execute(
                "SELECT component,payload,unique_in_source FROM signatures WHERE entry=?",
                (entry.rowid,),
            )
            return {
                key: (zlib.decompress(payload), unique) for key, payload, unique in rows
            }

    def locate(self, entry, original, *, digest=None, signatures=None):
        d = entry.definition
        if entry.digest == (
            digest if digest is not None else hashlib.sha256(original).hexdigest()
        ):
            d.validate(len(original))
            return d
        parts = _regions(d)
        signatures = self.signatures(entry) if signatures is None else signatures
        if set(parts) != set(signatures):
            raise ValueError("Incomplete map signatures in database")
        located = {}
        for key, region in parts.items():
            payload, unique = signatures[key]
            if unique:
                hits = _occurrences(payload, original, replace(region, start=0))
                if len(hits) == 1:
                    located[key] = hits[0]
        # An independently matched part also anchors a repeated part that retains
        # its exact position relative to it. Multiple conflicting anchors are ambiguous.
        deltas = {pos - parts[key].start for key, pos in located.items()}
        for key, region in parts.items():
            if key not in located:
                proposed = {
                    region.start + delta
                    for delta in deltas
                    if matches_at(
                        original, region, region.start + delta, signatures[key][0]
                    )
                }
                if len(proposed) != 1:
                    raise ValueError(
                        f"{key.upper()}: no unique exact match in this image"
                    )
                located[key] = next(iter(proposed))
        axes = {
            key: replace(getattr(d, key), offset=located[key])
            for key in ("x", "y")
            if key in located
        }
        result = replace(d, offset=located["table"], **axes)
        result.validate(len(original))
        return result


def matches_at(image, region, address, payload):
    """Compare actual cells, ignoring unrelated bytes between strided runs."""
    if address < 0 or address + len(payload) > len(image):
        return False
    if region.packed:
        return image.startswith(payload, address)
    return all(
        image.startswith(
            payload[i * region.stride : i * region.stride + region.width],
            address + i * region.stride,
        )
        for i in range(region.count)
    )


def recognize_saved(hits, image, path):
    """Apply stored properties only to structurally detected tables with matching signatures."""
    if not Path(path).exists() or not hits:
        return hits
    db = MapDatabase(path)
    by_shape = defaultdict(list)
    for i, candidate in enumerate(hits):
        d = candidate.definition
        by_shape[(d.rows, d.cols)].append((i, d.offset))
    digest = hashlib.sha256(image).hexdigest()
    found = defaultdict(list)
    for entry in db.entries():
        d = entry.definition
        candidates = by_shape.get((d.rows, d.cols), [])
        if not candidates:
            continue
        if entry.digest == digest:
            positions = [i for i, address in candidates if address == d.offset]
            resolved = db.locate(entry, image, digest=digest)
        else:
            signatures = db.signatures(entry)
            part = _regions(d)["table"]
            plausible = [
                (i, pos)
                for i, pos in candidates
                if matches_at(image, part, pos, signatures["table"][0])
            ]
            if not plausible:
                continue
            try:
                resolved = db.locate(entry, image, digest=digest, signatures=signatures)
            except ValueError:
                continue
            positions = [i for i, address in plausible if address == resolved.offset]
        for i in positions:
            found[i].append((entry.digest == digest, resolved))
    result = list(hits)
    for i, options in found.items():
        direct = [d for same, d in options if same]
        definitions = set(direct or [d for _, d in options])
        if len(definitions) == 1:
            result[i] = replace(
                result[i],
                definition=definitions.pop(),
                reason=f"Local map database · {result[i].reason}",
            )
    return result
