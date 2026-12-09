"""Transfer the changes to one map to the corresponding cells in other maps."""

from dataclasses import dataclass
from decimal import Decimal

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QVBoxLayout,
)


@dataclass
class Transfer:
    writes: list
    outside: int = 0
    zero_base: int = 0


def changed_cells(source, original, working):
    cells = []
    for r in range(source.rows):
        for c in range(source.cols):
            off = source.cell_offset(r, c)
            if original[off : off + source.width] == working[off : off + source.width]:
                continue
            before = Decimal(str(source.value(original, r, c)))
            after = Decimal(str(source.value(working, r, c)))
            cells.append((r, c, before, after))
    return cells


def transfer_changes(cells, target, working, mode):
    if mode not in ("absolute", "delta", "percent"):
        raise ValueError("Unknown transfer mode")
    transfer = Transfer([])
    for r, c, before, after in cells:
        if r >= target.rows or c >= target.cols:
            transfer.outside += 1
            continue
        if mode == "percent" and not before:
            transfer.zero_base += 1
            continue
        if mode == "absolute":
            value = after
        else:
            current = Decimal(str(target.value(working, r, c)))
            value = (
                current + (after - before)
                if mode == "delta"
                else current * (after / before)
            )
        try:
            new = target.encode(value)
        except (ValueError, ArithmeticError) as error:
            raise ValueError(
                f"{target.name}, cell {r + 1} × {c + 1}: {error}"
            ) from error
        offset = target.cell_offset(r, c)
        if working[offset : offset + target.width] != new:
            transfer.writes.append((offset, new))
    return transfer


def copy_map_changes(parent, document, source_definition, all_definitions):
    if source_definition is None:
        return False
    cells = changed_cells(source_definition, document.original, document.data)
    if not cells:
        QMessageBox.information(
            parent, "Transfer map changes", "The selected map has no changed cells."
        )
        return False
    targets = [d for d in all_definitions if d != source_definition]
    if not targets:
        QMessageBox.information(
            parent, "Transfer map changes", "Add another map to use as the destination."
        )
        return False
    dlg = QDialog(parent)
    dlg.setWindowTitle("Transfer map changes")
    dlg.resize(480, 380)
    layout = QVBoxLayout(dlg)
    summary = QLabel(f"{source_definition.name} · {len(cells)} changed cells")
    summary.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(summary)
    mode = QComboBox()
    for title, key in (
        ("Copy physical values", "absolute"),
        ("Add physical differences", "delta"),
        ("Apply percentage changes", "percent"),
    ):
        mode.addItem(title, key)
    layout.addWidget(mode)
    layout.addWidget(QLabel("Destination maps"))
    items = QListWidget()
    items.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
    for target in targets:
        item = QListWidgetItem(
            f"{target.name}   ·   0x{target.offset:X}   ·   {target.rows} × {target.cols}"
        )
        items.addItem(item)
    layout.addWidget(items)
    preview = QLabel()
    preview.setWordWrap(True)
    preview.setTextFormat(Qt.TextFormat.PlainText)
    layout.addWidget(preview)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    layout.addWidget(buttons)
    writes = []

    def update(*_):
        writes.clear()
        outside = zero_base = 0
        try:
            for index in items.selectedIndexes():
                result = transfer_changes(
                    cells, targets[index.row()], document.data, mode.currentData()
                )
                writes.extend(result.writes)
                outside += result.outside
                zero_base += result.zero_base
            message = f"{len(writes)} destination cell edits"
            if outside:
                message += f" · {outside} outside destination dimensions"
            if zero_base:
                message += f" · {zero_base} undefined percentages from zero"
            ordered = sorted(writes)
            if any(
                start + len(data) > next_start
                for (start, data), (next_start, _) in zip(ordered, ordered[1:])
            ):
                raise ValueError(
                    "Some destinations share the same bytes. Select one definition for each region."
                )
        except (ValueError, ArithmeticError) as error:
            message = str(error)
            writes.clear()
        preview.setText(message)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(bool(writes))

    mode.currentIndexChanged.connect(update)
    items.itemSelectionChanged.connect(update)
    buttons.accepted.connect(dlg.accept)
    buttons.rejected.connect(dlg.reject)
    update()
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return False
    return document.apply_writes(writes, "Transfer map changes")
