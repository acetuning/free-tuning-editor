"""Editable fixed-length firmware image, undo history and local project archives."""

from __future__ import annotations

import json
import os
import tempfile
import zipfile
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Edit:
    offset: int
    before: bytes
    after: bytes


@dataclass(frozen=True, slots=True)
class MetadataEdit:
    before: object
    after: object
    restore: Callable[[object], None]


class Document:
    def __init__(
        self, original: bytes, name: str = "Untitled.bin", base_address: int = 0
    ):
        self.original = bytes(original)
        self.data = bytearray(original)
        self.name = name
        self.base_address = base_address
        self._history: list[tuple[str, list[Edit] | MetadataEdit]] = []
        self._cursor = 0
        self._saved_cursor = 0
        self.revision = 0
        self.byte_revision = 0
        self.last_byte_ranges: tuple[tuple[int, int], ...] = ()
        self.listeners: list[Callable[[], None]] = []

    @property
    def can_undo(self) -> bool:
        return self._cursor > 0

    @property
    def can_redo(self) -> bool:
        return self._cursor < len(self._history)

    @property
    def dirty(self) -> bool:
        return self._saved_cursor != self._cursor

    def mark_saved(self):
        self._saved_cursor = self._cursor

    def _record(self, label: str, changes: list[Edit] | MetadataEdit):
        if self._saved_cursor > self._cursor:
            self._saved_cursor = -1
        self._history[self._cursor :] = [(label, changes)]
        self._cursor += 1
        self._notify()

    def _notify(self):
        self.revision += 1
        for callback in tuple(self.listeners):
            callback()

    def _bytes_changed(self, edits):
        self.byte_revision += 1
        # Cache invalidation spans. Dense imports invalidate their bounding range
        # without retaining a second entry per edit in the undo transaction.
        if len(edits) > 64:
            self.last_byte_ranges = (
                (edits[0].offset, edits[-1].offset + len(edits[-1].after)),
            )
        else:
            self.last_byte_ranges = tuple(
                (e.offset, e.offset + len(e.after)) for e in edits
            )

    def write(self, offset: int, data: bytes, label: str = "Edit") -> bool:
        return self.apply_writes([(offset, data)], label)

    def apply_metadata(
        self, before, after, restore_callback, label: str = "Map properties"
    ) -> bool:
        if before == after:
            return False
        edit = MetadataEdit(before, after, restore_callback)
        edit.restore(edit.after)
        self._record(label, edit)
        return True

    def apply_writes(
        self, writes: Iterable[tuple[int, bytes]], label: str = "Edit"
    ) -> bool:
        edits: list[Edit] = []
        end = 0
        for offset, payload in sorted(writes, key=lambda item: item[0]):
            data = bytes(payload)
            if offset < end or offset < 0 or offset + len(data) > len(self.data):
                raise ValueError(
                    f"Overlapping or out-of-range write at file offset {offset:#x}"
                )
            end = offset + len(data)
            before = bytes(self.data[offset:end])
            if before != data:
                edits.append(Edit(offset, before, data))
        if not edits:
            return False
        for edit in edits:
            self.data[edit.offset : edit.offset + len(edit.after)] = edit.after
        self._bytes_changed(edits)
        self._record(label, edits)
        return True

    def undo(self) -> bool:
        if not self.can_undo:
            return False
        changes = self._history[self._cursor - 1][1]
        if isinstance(changes, MetadataEdit):
            changes.restore(changes.before)
        else:
            for edit in changes:
                self.data[edit.offset : edit.offset + len(edit.before)] = edit.before
            self._bytes_changed(changes)
        self._cursor -= 1
        self._notify()
        return True

    def redo(self) -> bool:
        if not self.can_redo:
            return False
        changes = self._history[self._cursor][1]
        if isinstance(changes, MetadataEdit):
            changes.restore(changes.after)
        else:
            for edit in changes:
                self.data[edit.offset : edit.offset + len(edit.after)] = edit.after
            self._bytes_changed(changes)
        self._cursor += 1
        self._notify()
        return True


@contextmanager
def atomic_file(path: Path | str) -> Iterator:
    destination = Path(path)
    with tempfile.NamedTemporaryFile(
        dir=destination.parent, prefix=".saving-", delete=False
    ) as stream:
        temporary = Path(stream.name)
    try:
        with temporary.open("wb") as stream:
            yield stream
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)


def export_binary(path: Path | str, doc: Document) -> None:
    with atomic_file(path) as output:
        output.write(doc.data)


def save_project(path: Path | str, doc: Document, maps: list[dict]) -> None:
    manifest = {
        "format": "tunersbay-project",
        "version": 1,
        "name": doc.name,
        "base_address": doc.base_address,
        "maps": maps,
    }
    encoded = json.dumps(manifest, ensure_ascii=False, allow_nan=False).encode("utf-8")
    with (
        atomic_file(path) as stream,
        zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive,
    ):
        archive.writestr("project.json", encoded)
        archive.writestr("original.bin", doc.original)
        archive.writestr("edited.bin", doc.data)
    doc.mark_saved()


def load_project(path: Path | str) -> tuple[Document, list[dict]]:
    try:
        with zipfile.ZipFile(path) as archive:
            manifest = json.loads(archive.read("project.json"))
            if (
                not isinstance(manifest, dict)
                or manifest.get("format") != "tunersbay-project"
                or manifest.get("version") != 1
            ):
                raise ValueError("Unrecognized project format or version")
            maps = manifest["maps"]
            if not isinstance(maps, list) or not all(
                isinstance(item, dict) for item in maps
            ):
                raise ValueError("Invalid map list in project")
            name = manifest["name"]
            if not isinstance(name, str):
                raise ValueError("Invalid file name in project")
            base = manifest.get("base_address", 0)
            if type(base) is not int or base < 0:
                raise ValueError("Invalid base address in project")
            document = Document(archive.read("original.bin"), name, base)
            edited = archive.read("edited.bin")
            if len(edited) != len(document.original):
                raise ValueError("Original and edited image sizes differ in project")
            document.data[:] = edited
            return document, maps
    except (zipfile.BadZipFile, KeyError, RuntimeError) as error:
        raise ValueError(f"Cannot open project: {error}") from error
