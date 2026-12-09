"""Local file and project change imports. All writes go through the document history."""

from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QInputDialog,
    QPushButton,
    QSpinBox,
    QTableView,
    QVBoxLayout,
)

from . import changes
from .document import Document, load_project


HEX_SUFFIXES = {".hex", ".ihex", ".ihx"}
SREC_SUFFIXES = {
    ".s19",
    ".s28",
    ".s37",
    ".srec",
    ".srecord",
    ".mot",
    ".s1",
    ".s2",
    ".s3",
}
FILTERS = {
    "modified": ("Modified binary", "Binary images (*.bin *.ori *.mod);;All files (*)"),
    "pair": ("Reference original", "Binary images (*.bin *.ori *.mod);;All files (*)"),
    "ols": (
        "Project with original and modified versions",
        "WinOLS project (*.ols);;All files (*)",
    ),
    "project": ("Project with edits", "Tuner'sBay project (*.tbproj);;All files (*)"),
    "patch": ("Open change set", "Tuner'sBay patch (*.tbpatch);;All files (*)"),
    "ips": ("Open IPS patch", "IPS patch (*.ips);;All files (*)"),
    "ihex": ("Open Intel HEX records", "Intel HEX (*.hex *.ihex *.ihx);;All files (*)"),
    "srec": (
        "Open Motorola S-records",
        "Motorola S-record (*.s19 *.s28 *.s37 *.srec *.srecord *.mot *.s1 *.s2 *.s3);;All files (*)",
    ),
}


def _version(parent, labels, suggested, title):
    items = [f"{i}  ·  {label}" for i, label in enumerate(labels)]
    selected, ok = QInputDialog.getItem(
        parent, title, "Version", items, suggested, False
    )
    return items.index(selected) if ok else None


def _different_image_sizes(parent, original_size, selected_size):
    dialog = QMessageBox(parent)
    dialog.setIcon(QMessageBox.Icon.Information)
    dialog.setWindowTitle("Different firmware image sizes")
    dialog.setText(
        f"The original has {original_size:,} bytes and this version has {selected_size:,}. "
        "A comparison requires equal-length images."
    )
    choose = dialog.addButton(
        "Choose another version", QMessageBox.ButtonRole.ActionRole
    )
    standalone = dialog.addButton(
        "Open selected image standalone", QMessageBox.ButtonRole.AcceptRole
    )
    dialog.addButton(QMessageBox.StandardButton.Cancel)
    dialog.setDefaultButton(choose)
    dialog.exec()
    if dialog.clickedButton() is standalone:
        return "standalone"
    return "choose" if dialog.clickedButton() is choose else "cancel"


def open_image(parent, path) -> Document | None:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix == ".ols":
        labels, original = changes.ols_versions(path)
        base = None
        while True:
            index = (
                _version(parent, labels, original, "Open firmware version")
                if len(labels) > 1
                else original
            )
            if index is None:
                return None
            if base is None:
                base = changes.ols_image(path, original)
            name = f"{path.stem} [{labels[index]}].bin"
            document = Document(base, name)
            if index == original:
                return document
            selected = changes.ols_image(path, index)
            if len(base) == len(selected):
                edits = (
                    (e.offset, e.after) for e in changes.differences(base, selected)
                )
                document.apply_writes(edits, f"Open version {labels[index]}")
                document.mark_saved()
                return document
            decision = _different_image_sizes(parent, len(base), len(selected))
            if decision == "standalone":
                return Document(selected, name)
            if decision == "cancel":
                return None
    if suffix in HEX_SUFFIXES | SREC_SUFFIXES:
        records = changes.address_records(
            path, "ihex" if suffix in HEX_SUFFIXES else "srec"
        )
        image, base = changes.flatten_records(records)
        return Document(image, path.with_suffix(".bin").name, base)
    return Document(path.read_bytes(), path.name)


class RangeModel(QAbstractTableModel):
    columns = (
        "Apply",
        "File offset",
        "Bytes",
        "Expected",
        "Current",
        "Imported",
        "Status",
    )

    def __init__(self, ranges):
        super().__init__()
        self.ranges = ranges
        self.checked = {i for i, row in enumerate(ranges) if row.status == "Ready"}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.ranges)

    def columnCount(self, parent=QModelIndex()):
        return len(self.columns)

    def headerData(self, section, orientation, role):
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
        ):
            return self.columns[section]

    def flags(self, index):
        flags = super().flags(index)
        if (
            index.isValid()
            and index.column() == 0
            and self.ranges[index.row()].status == "Ready"
        ):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index, role):
        if not index.isValid():
            return None
        i, col = index.row(), index.column()
        row = self.ranges[i]
        if (
            role == Qt.ItemDataRole.CheckStateRole
            and col == 0
            and row.status == "Ready"
        ):
            return (
                Qt.CheckState.Checked if i in self.checked else Qt.CheckState.Unchecked
            )
        if role == Qt.ItemDataRole.DisplayRole:
            if 3 <= col <= 5:
                data = (row.before, row.current, row.after)[col - 3]
                return data[:8].hex(" ").upper() + (" …" if len(data) > 8 else "")
            return (
                "",
                f"{row.offset:#X}",
                str(len(row.after)),
                "",
                "",
                "",
                row.status,
            )[col]
        if role == Qt.ItemDataRole.ToolTipRole and 3 <= col <= 5:
            data = (row.before, row.current, row.after)[col - 3]
            return data[:128].hex(" ").upper() + (" …" if len(data) > 128 else "")

    def setData(self, index, value, role):
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != 0:
            return False
        if self.ranges[index.row()].status != "Ready":
            return False
        if Qt.CheckState(value) == Qt.CheckState.Checked:
            self.checked.add(index.row())
        else:
            self.checked.discard(index.row())
        self.dataChanged.emit(index, index)
        return True


class ReviewChanges(QDialog):
    def __init__(self, parent, ranges, description, donor=False):
        super().__init__(parent)
        self.resize(900, 480)
        self.setWindowTitle("Review imported changes")
        form = QVBoxLayout(self)
        description_label = QLabel(description)
        description_label.setWordWrap(True)
        form.addWidget(description_label)
        self.model = RangeModel(ranges)
        table = QTableView()
        table.setModel(self.model)
        table.setAlternatingRowColors(True)
        table.verticalHeader().hide()
        table.horizontalHeader().setStretchLastSection(True)
        for col, width in enumerate((48, 96, 65, 144, 144, 144)):
            table.setColumnWidth(col, width)
        form.addWidget(table)
        ready = sum(len(r.after) for r in ranges if r.status == "Ready")
        total = sum(len(r.after) for r in ranges)
        self.compatibility = round(100 * ready / total, 2) if total else 0.0
        counts = {
            s: sum(len(r.after) for r in ranges if r.status == s)
            for s in ("Conflict", "Already present", "Outside image")
        }
        form.addWidget(
            QLabel(
                f"{ready:,} ready  ·  {counts['Conflict']:,} conflicting  ·  "
                f"{counts['Already present']:,} already present  ·  {counts['Outside image']:,} outside  (bytes)"
            )
        )
        row = QHBoxLayout()
        self.minimum = QSpinBox()
        self.minimum.setRange(0, 100)
        self.minimum.setSuffix("%")
        self.minimum.setValue(70 if donor else 0)
        if donor:
            row.addWidget(
                QLabel(f"Ready {self.compatibility:.2f}%   ·   Minimum to apply")
            )
            row.addWidget(self.minimum)
        else:
            self.minimum.hide()
        for label, check in (("Select ready", True), ("Clear selection", False)):
            button = QPushButton(label)
            button.clicked.connect(lambda _, value=check: self.select(value))
            row.addWidget(button)
        row.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply = buttons.addButton(
            "Apply selected", QDialogButtonBox.ButtonRole.AcceptRole
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        form.addLayout(row)
        self.model.dataChanged.connect(self.update_button)
        self.minimum.valueChanged.connect(self.update_button)
        self.update_button()

    def select(self, checked):
        self.model.beginResetModel()
        self.model.checked = {
            i
            for i, r in enumerate(self.model.ranges)
            if checked and r.status == "Ready"
        }
        self.model.endResetModel()
        self.update_button()

    def update_button(self, *_):
        self.apply.setText(f"Apply selected ({len(self.model.checked):,})")
        self.apply.setEnabled(
            bool(self.model.checked) and self.compatibility >= self.minimum.value()
        )

    def selection(self):
        return (self.model.ranges[i] for i in sorted(self.model.checked))


def run_import(parent, doc, mode, path=None) -> bool:
    if path is None:
        title, mask = FILTERS[mode]
        path, _ = QFileDialog.getOpenFileName(parent, title, "", mask)
        if not path:
            return False
    try:
        return _load_import(parent, doc, mode, Path(path))
    except (OSError, ValueError, RuntimeError) as error:
        QMessageBox.warning(parent, "Import changes", str(error))
        return False


def _load_import(parent, doc, mode, path):
    shift = 0
    description = path.name
    donor = mode in {"pair", "ols", "project"}
    if donor:
        if mode == "ols":
            labels, index = changes.ols_versions(path)
            if len(labels) < 2:
                raise ValueError("This project contains only one firmware version")
            other = next(i for i in range(len(labels)) if i != index)
            modified = _version(parent, labels, other, "Select modified version")
            if modified is None:
                return False
            ori, mod = changes.ols_image(path, index), changes.ols_image(path, modified)
            description += f"  ·  {labels[index]} → {labels[modified]}"
        elif mode == "project":
            reference, _ = load_project(path)
            ori, mod = reference.original, reference.data
        else:
            mod_path, _ = QFileDialog.getOpenFileName(
                parent, "Reference modified", str(path.parent), FILTERS["modified"][1]
            )
            if not mod_path:
                return False
            ori, mod = path.read_bytes(), Path(mod_path).read_bytes()
            description += f" → {Path(mod_path).name}"
        shift, score = changes.reference_shift(doc.original, ori)
        alignment = (
            "equal-length images"
            if len(doc.original) == len(ori)
            else f"anchor score {score:.2f}%"
        )
        description += f"  ·  file offset shift {shift:+#x} ({alignment})"
        edits = changes.differences(ori, mod)
    elif mode == "modified":
        edits = changes.differences(doc.original, path.read_bytes())
    elif mode == "patch":
        edits = changes.read_patch(path, len(doc.data))
    elif mode == "ips":
        edits = changes.differences(
            doc.original, changes.ips_image(path.read_bytes(), doc.original)
        )
        description += "  ·  expected bytes taken from this project's original"
    else:
        records = changes.address_records(path, mode)
        address = doc.base_address
        first_record = records[0][0]
        prompt = f"ECU address at file offset 0 (first record is {first_record:#x})"
        value, ok = QInputDialog.getText(
            parent, "Address mapping", prompt, text=f"0x{address:X}"
        )
        if not ok:
            return False
        address = int(value.strip(), 0)
        if not 0 <= address <= 0xFFFFFFFF:
            raise ValueError("Image base must be an unsigned 32-bit address")
        edits = changes.addressed_edits(records, address, doc.original)
        description += f"  ·  base {address:#x}  ·  expected bytes taken from this project's original"
    ranges = changes.preview(doc.data, edits, shift)
    if not ranges:
        QMessageBox.information(
            parent, "Import changes", "No changed bytes in this source."
        )
        return False
    review = ReviewChanges(parent, ranges, description, donor)
    return bool(
        review.exec()
        and changes.apply_selected(doc, review.selection(), f"Import {path.name}")
    )


def export_patch(parent, doc):
    path, _ = QFileDialog.getSaveFileName(
        parent,
        "Save change set",
        Path(doc.name).stem + ".tbpatch",
        "Tuner'sBay patch (*.tbpatch)",
    )
    if path:
        try:
            dest = Path(path)
            changes.save_patch(
                dest if dest.suffix else dest.with_suffix(".tbpatch"), doc
            )
        except (OSError, ValueError) as error:
            QMessageBox.warning(parent, "Export change set", str(error))
