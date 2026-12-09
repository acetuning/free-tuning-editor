"""Compare ORI/MOD data and transfer selected differences to the open image."""

from __future__ import annotations

import json
import struct
import subprocess
import tempfile
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

from .document import Document, Edit, atomic_file


def payload_locations(image, payload):
    """Return up to two exact file offsets, including overlapping occurrences."""
    if not payload:
        return ()
    first = image.find(payload)
    if first < 0:
        return ()
    second = image.find(payload, first + 1)
    return (first,) if second < 0 else (first, second)


def differences(original: bytes, modified: bytes | bytearray) -> Iterator[Edit]:
    if len(original) != len(modified):
        raise ValueError(
            "Reference original and modified images must have equal length"
        )
    start = None
    for block in range(0, len(original), 65536):
        a = original[block : block + 65536]
        b = modified[block : block + 65536]
        if a == b:
            if start is not None:
                yield Edit(start, original[start:block], bytes(modified[start:block]))
                start = None
            continue
        for i, (before, after) in enumerate(zip(a, b), block):
            if before != after:
                if start is None:
                    start = i
            elif start is not None:
                yield Edit(start, original[start:i], bytes(modified[start:i]))
                start = None
    if start is not None:
        yield Edit(start, original[start:], bytes(modified[start:]))


def reference_shift(project: bytes, reference: bytes) -> tuple[int, float]:
    """Vote on shifts using the original editor's windows, then validate the top eight."""
    if not project or not reference:
        raise ValueError("Cannot align an empty image")
    size = len(reference)
    if len(project) == size:
        return 0, 100.0
    votes: Counter[int] = Counter()
    for width in (96, 64, 48, 32):
        if size < width:
            continue
        offsets = [
            0,
            *(
                max(0, int(size * x) - width // 2)
                for x in (0.12, 0.28, 0.44, 0.60, 0.76)
            ),
            size - width,
        ]
        for offset in dict.fromkeys(offsets):
            anchor = reference[offset : offset + width]
            if len(anchor) != width or len(set(anchor)) < max(6, width // 8):
                continue
            pos = 0
            for _ in range(6):
                hit = project.find(anchor, pos)
                if hit == -1:
                    break
                votes[hit - offset] += width
                pos = hit + width // 2
        if votes:
            break
    best = None
    checks = dict.fromkeys(
        [0, *(int(size * x) for x in (0.10, 0.25, 0.50, 0.75)), max(0, size - 32)]
    )
    for shift, _ in votes.most_common(8):
        matched = checked = 0
        for offset in checks:
            target = offset + shift
            if offset + 32 <= size and 0 <= target <= len(project) - 32:
                matched += sum(
                    a == b
                    for a, b in zip(
                        project[target : target + 32], reference[offset : offset + 32]
                    )
                )
                checked += 32
        if checked:
            score = round(100 * matched / checked, 2)
            if best is None or score > best[1]:
                best = (shift, score)
    if best is None:
        raise ValueError("No matching windows found to align these two images")
    return best


@dataclass(frozen=True, slots=True)
class Range:
    offset: int
    before: bytes
    current: bytes
    after: bytes
    status: str


def preview(
    data: bytes | bytearray, edits: Iterable[Edit], shift: int = 0
) -> list[Range]:
    ranges: list[Range] = []
    for edit in edits:
        base = edit.offset + shift
        start = 0
        previous = None
        for index in range(len(edit.after) + 1):
            target = base + index
            if index == len(edit.after):
                status = None
            elif not 0 <= target < len(data):
                status = "Outside image"
            elif data[target] == edit.after[index]:
                status = "Already present"
            elif data[target] == edit.before[index]:
                status = "Ready"
            else:
                status = "Conflict"
            if status != previous:
                if previous is not None:
                    current = (
                        bytes(data[base + start : target])
                        if previous != "Outside image"
                        else b""
                    )
                    ranges.append(
                        Range(
                            base + start,
                            edit.before[start:index],
                            current,
                            edit.after[start:index],
                            previous,
                        )
                    )
                start = index
                previous = status
    return ranges


def apply_selected(
    doc: Document, ranges: Iterable[Range], label: str = "Import changes"
) -> bool:
    writes = []
    for row in ranges:
        if row.status != "Ready":
            raise ValueError(f"Range at {row.offset:#x} is {row.status.lower()}")
        if doc.data[row.offset : row.offset + len(row.current)] != row.current:
            raise ValueError("The target changed after preview; reopen the import")
        writes.append((row.offset, row.after))
    return doc.apply_writes(writes, label)


def save_patch(path: str | Path, document: Document):
    edits = [
        {"offset": e.offset, "before": e.before.hex(), "after": e.after.hex()}
        for e in differences(document.original, document.data)
    ]
    record = {
        "format": "tunersbay-patch",
        "version": 1,
        "image_size": len(document.data),
        "edits": edits,
    }
    with atomic_file(path) as output:
        output.write(json.dumps(record, separators=(",", ":")).encode())


def read_patch(path: str | Path, size: int) -> list[Edit]:
    record = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if (
        not isinstance(record, dict)
        or record.get("format") != "tunersbay-patch"
        or record.get("version") != 1
    ):
        raise ValueError("Unrecognized patch format or version")
    if record.get("image_size") != size:
        raise ValueError("Patch and target image sizes differ")
    result = []
    end = 0
    try:
        for row in record["edits"]:
            pos, before, after = (
                row["offset"],
                bytes.fromhex(row["before"]),
                bytes.fromhex(row["after"]),
            )
            if (
                type(pos) is not int
                or pos < end
                or len(before) != len(after)
                or pos + len(after) > size
            ):
                raise ValueError("Invalid patch range")
            end = pos + len(after)
            result.append(Edit(pos, before, after))
    except (KeyError, TypeError) as error:
        raise ValueError("Invalid patch record") from error
    return result


def ips_image(payload: bytes, original: bytes) -> bytearray:
    if not payload.startswith(b"PATCH"):
        raise ValueError("Missing IPS header")
    result = bytearray(original)
    cursor = 5

    def take(count):
        nonlocal cursor
        value = payload[cursor : cursor + count]
        if len(value) != count:
            raise ValueError("Truncated IPS record")
        cursor += count
        return value

    while True:
        marker = take(3)
        if marker == b"EOF":
            break
        offset = int.from_bytes(marker, "big")
        size = int.from_bytes(take(2), "big")
        if size:
            data = take(size)
        else:
            repeat = int.from_bytes(take(2), "big")
            data = take(1) * repeat
        if offset + len(data) > len(result):
            raise ValueError("IPS record would extend the image")
        result[offset : offset + len(data)] = data
    tail = payload[cursor:]
    if tail and (len(tail) != 3 or int.from_bytes(tail, "big") != len(result)):
        raise ValueError("Invalid IPS trailer or requested image size change")
    return result


def engine_command(*args) -> str:
    from .detection import engine_path

    run = subprocess.run(
        [str(engine_path()), "definitions", *map(str, args)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if run.returncode:
        raise ValueError(
            run.stderr.strip() or f"Reader exited with status {run.returncode}"
        )
    return run.stdout


def ols_versions(path: Path) -> tuple[list[str], int]:
    versions = json.loads(engine_command("images", path))
    return versions["labels"], versions["original"]


def ols_image(path: Path, index: int) -> bytes:
    with tempfile.TemporaryDirectory() as directory:
        output = Path(directory) / "image.bin"
        engine_command("images", path, index, output)
        return output.read_bytes()


def address_records(path: Path, kind: str) -> list[tuple[int, bytes]]:
    with tempfile.TemporaryDirectory() as directory:
        packed = Path(directory) / "records.bin"
        engine_command("records", kind, path, packed)
        with packed.open("rb") as stream:
            records = []
            while header := stream.read(8):
                address, size = struct.unpack(">II", header)
                data = stream.read(size)
                if len(data) != size:
                    raise ValueError("Truncated address record")
                records.append((address, data))
    # Normalize adjacent records so a 16-byte line boundary does not split a map change.
    records.sort(key=lambda item: item[0])
    groups = []
    chunks = bytearray()
    base = 0
    for address, data in records:
        end = base + len(chunks)
        if not chunks or address > end:
            if chunks:
                groups.append((base, bytes(chunks)))
            base, chunks = address, bytearray(data)
        else:
            overlap = min(len(data), end - address)
            if chunks[address - base : address - base + overlap] != data[:overlap]:
                raise ValueError(f"Conflicting address records at {address:#x}")
            chunks.extend(data[overlap:])
    if chunks:
        groups.append((base, bytes(chunks)))
    if not groups:
        raise ValueError("The file contains no addressed data records")
    return groups


def addressed_edits(records, base: int, original: bytes) -> Iterator[Edit]:
    for address, data in records:
        pos = address - base
        if pos < 0 or pos + len(data) > len(original):
            raise ValueError(
                f"Record at {address:#x} extends outside this image at base {base:#x}"
            )
        for edit in differences(original[pos : pos + len(data)], data):
            yield Edit(pos + edit.offset, edit.before, edit.after)


def flatten_records(records: list[tuple[int, bytes]]) -> tuple[bytes, int]:
    if not records:
        raise ValueError("The file contains no addressed data records")
    base = records[0][0]
    span = records[-1][0] + len(records[-1][1]) - base
    if span > 256 * 1024 * 1024:
        raise ValueError(
            "Address records span more than 256 MiB; import a region into an existing image"
        )
    image = bytearray(b"\xff") * span
    for address, data in records:
        pos = address - base
        image[pos : pos + len(data)] = data
    return bytes(image), base
