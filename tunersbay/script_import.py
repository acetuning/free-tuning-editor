"""Preview WinOLS text search/replace instructions as changes to a local image."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
import re
import shlex

from . import changes

ENCODINGS = {
    "ebyte": (1, "little"),
    "elohi": (2, "little"),
    "ehilo": (2, "big"),
    "elohilohi": (4, "little"),
    "ehilohilo": (4, "big"),
    "edword": (4, "little"),
}
MODES = {"absolute", "difference2", "percent"}


@dataclass(frozen=True)
class ScriptCommand:
    line: int
    operation: str
    group: str
    width: int = 1
    order: str = "little"
    address: int = 0
    reach: int = 0
    tolerance: int = 0
    choice: str = ""
    mode: str = ""
    values: tuple = ()


def _error(line, reason):
    raise ValueError(f"Line {line}: {reason}")


def _integer(token):
    token = token.strip()
    if token.lower().lstrip("+-").startswith("0x"):
        return int(token, 16)
    return int(token, 10)


def parse_script(text):
    blocks = {"requires": [], "executable": []}
    seen = set()
    block = None
    modes = ["absolute"]
    for line, raw in enumerate(text.splitlines(), 1):
        try:
            # The supported strings are numeric lists, version numbers and group names.
            words = shlex.split(raw.partition("//")[0], comments=False, posix=True)
        except ValueError as exc:
            _error(line, str(exc))
        if not words:
            continue
        op, *args = words
        op = op.lower()
        if op in {"begin_requires", "begin_executable"}:
            new = op.removeprefix("begin_")
            if args or block or new in seen:
                _error(line, f"unexpected {op} or unsupported block options")
            seen.add(new)
            block = new
            continue
        if op in {"end_requires", "end_executable"}:
            if args or block != op.removeprefix("end_"):
                _error(line, f"unmatched {op}")
            block = None
            continue
        if block is None:
            if op == "replace_mode":
                modes = [a.lower() for a in args]
                if (
                    not modes
                    or not (modes == ["all"] or set(modes) <= MODES)
                    or len(set(modes)) != len(modes)
                ):
                    _error(line, "invalid replacement mode selection")
            elif (
                op == "requires_winols"
                and len(args) == 1
                and re.fullmatch(r"\d+(?:\.\d+){1,2}", args[0])
            ):
                # Version gates older tolerance semantics. Non-exact tolerance
                # matches are not interpreted by this reader.
                pass
            elif op == "requires_hexdump" and not args:
                pass
            else:
                _error(line, f"unsupported global instruction {op!r}")
            continue
        if op == "unique" and len(args) == 1:
            blocks[block].append(ScriptCommand(line, op, args[0]))
            continue
        if (
            op not in {"search", "replace"}
            or len(args) != 6
            or (block == "requires" and op == "replace")
        ):
            _error(line, f"unsupported instruction or arguments in {block}: {op!r}")
        group, fmt, address, a, b, values = args
        try:
            width, endian = ENCODINGS[fmt.lower()]
            address = _integer(address)
            if address < 0:
                raise ValueError("negative start address")
            if op == "search":
                reach = _integer(a)
                if reach < 0 or not re.fullmatch(r"\d+%", b) or int(b[:-1]) > 100:
                    raise ValueError("invalid search deviation/tolerance")
                choice = mode = ""
                tolerance = int(b[:-1])
            else:
                choice, mode = a.lower(), b.lower()
                if choice not in {"all", "best"} or mode not in MODES:
                    raise ValueError(f"unsupported replace options {choice} {mode}")
                reach = tolerance = 0
            packed = []
            for token in values.split():
                if token in {"?", "??"}:
                    packed.append(None)
                elif mode == "percent" and re.fullmatch(
                    r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", token
                ):
                    packed.append(Decimal(token))
                else:
                    v = _integer(token)
                    if mode not in {"difference2", "percent"}:
                        if not -(1 << (width * 8 - 1)) <= v < (1 << (width * 8)):
                            raise ValueError(f"value {token} exceeds {fmt}")
                        v %= 1 << (width * 8)
                    packed.append(v)
            if not packed:
                raise ValueError("empty cell sequence")
        except (ValueError, KeyError) as exc:
            _error(line, f"invalid {op}: {exc}")
        blocks[block].append(
            ScriptCommand(
                line,
                op,
                group,
                width,
                endian,
                address,
                reach,
                tolerance,
                choice,
                mode,
                tuple(packed),
            )
        )
    last = max(1, len(text.splitlines()))
    if block:
        _error(last, f"unterminated {block} block")
    if "executable" not in seen:
        _error(last, "missing executable block")
    return blocks, modes


@dataclass
class Hits:
    offsets: tuple | range
    only_proven_at_zero: bool = False


def _search(c, image, previous):
    pattern = bytearray()
    tokens = []
    for value in c.values:
        if value is None:
            if pattern:
                tokens.append(re.escape(bytes(pattern)))
                pattern.clear()
            tokens.append(b"." * c.width)
        else:
            pattern.extend(value.to_bytes(c.width, c.order))
    if pattern:
        tokens.append(re.escape(bytes(pattern)))
    expression = re.compile(b"".join(tokens), re.DOTALL)
    length = c.width * len(c.values)
    low = max(0, c.address - c.reach)
    high = min(len(image) - length, c.address + c.reach)
    if c.tolerance or (previous and previous.only_proven_at_zero):
        if (
            (previous is None or 0 in previous.offsets)
            and low <= c.address <= high
            and expression.match(image, c.address)
        ):
            unknown = (high != low) and (
                previous is None
                or previous.only_proven_at_zero
                or len(previous.offsets) > 1
            )
            return Hits((0,), unknown)
        _error(
            c.line, f"{c.group}: nonzero tolerance would require approximate matching"
        )
    if previous is not None:
        hits = tuple(
            offset
            for offset in previous.offsets
            if low <= c.address + offset <= high
            and expression.match(image, c.address + offset)
        )
    elif high < low:
        hits = ()
    elif all(x is None for x in c.values):
        hits = range(low - c.address, high - c.address + 1)
    else:
        # A zero-width lookahead also finds overlapping occurrences.
        overlap = re.compile(b"(?=" + expression.pattern + b")", re.DOTALL)
        hits = tuple(
            m.start() - c.address for m in overlap.finditer(image, low, high + length)
        )
    if not hits:
        _error(c.line, f"{c.group}: search found no matching position")
    return Hits(hits)


def _positions(c, group):
    if group.only_proven_at_zero and c.choice != "best":
        _error(
            c.line,
            f"{c.group}: nonzero tolerance cannot establish every matching offset",
        )
    if c.choice == "all":
        return group.offsets
    if isinstance(group.offsets, range):
        return (min(max(0, group.offsets.start), group.offsets.stop - 1),)
    nearest = min(group.offsets, key=abs)
    if nearest and -nearest in group.offsets:
        _error(c.line, f"{c.group}: two equally close matches for best")
    return (nearest,)


def _replace(c, offsets, data):
    for shift in offsets:
        start = c.address + shift
        if not 0 <= start <= len(data) - len(c.values) * c.width:
            _error(
                c.line,
                f"{c.group}: replacement at {start:#x} extends outside the image",
            )
        for idx, value in enumerate(c.values):
            if value is None:
                continue
            at = start + c.width * idx
            raw = int.from_bytes(data[at : at + c.width], c.order)
            if c.mode == "difference2":
                value = raw + value
            elif c.mode == "percent":
                v = Decimal(raw) * (100 + value) / 100
                if v != v.to_integral_value():
                    _error(
                        c.line,
                        "percent replacement would require fractional-cell rounding",
                    )
                value = int(v)
            if not 0 <= value < (1 << c.width * 8):
                _error(
                    c.line, f"{c.group}: result outside unsigned {c.width * 8}-bit cell"
                )
            data[at : at + c.width] = value.to_bytes(c.width, c.order)


def script_image(parsed, original, mode=None):
    """Apply supported operations to a temporary copy. Exceptions leave the document untouched."""
    blocks, modes = parsed
    mode = mode or modes[0]
    if mode not in modes:
        raise ValueError(f"Replacement mode {mode} was not declared by this script")
    work = bytearray(original)
    for section in ("requires", "executable"):
        groups = {}
        for c in blocks[section]:
            if c.operation == "search":
                groups[c.group] = _search(c, work, groups.get(c.group))
                continue
            if c.operation == "replace" and mode not in {"all", c.mode}:
                continue
            hits = groups.get(c.group)
            if hits is None:
                _error(c.line, f"undefined search group {c.group!r} in {section}")
            if c.operation == "unique":
                if hits.only_proven_at_zero or len(hits.offsets) != 1:
                    _error(c.line, f"{c.group}: group does not have one proven match")
            else:
                _replace(c, _positions(c, hits), work)
    return work


def import_script(parent, doc, path=None):
    from PySide6.QtWidgets import QFileDialog, QInputDialog, QMessageBox
    from .change_ui import ReviewChanges
    from .definitions import _text

    if path is None:
        selected, _ = QFileDialog.getOpenFileName(
            parent,
            "Import a WinOLS text change script",
            "",
            "WinOLS text scripts (*.winolsskript);;All files (*)",
        )
        if not selected:
            return False
        path = selected
    path = Path(path)
    try:
        parsed = parse_script(_text(path.read_bytes()))
        modes = parsed[1]
        mode = modes[0]
        if len(modes) > 1:
            mode, ok = QInputDialog.getItem(
                parent, "Replacement mode", "Replacement mode", modes, 0, False
            )
            if not ok:
                return False
        modified = script_image(parsed, doc.original, mode)
        preview = changes.preview(doc.data, changes.differences(doc.original, modified))
        if not preview:
            QMessageBox.information(
                parent,
                "Import script",
                "The script produces no changes to the original.",
            )
            return False
        dialog = ReviewChanges(
            parent,
            preview,
            f"{path.name} · {mode} · evaluated against the project original",
        )
        return bool(
            dialog.exec()
            and changes.apply_selected(doc, dialog.selection(), f"Import {path.name}")
        )
    except (OSError, ValueError) as exc:
        QMessageBox.warning(parent, "Import script", str(exc))
        return False
