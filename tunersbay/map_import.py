"""Transfer changed calibration cells between maps with independent file locations."""

import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
)

from . import changes
from .change_ui import _version
from .definitions import load_definitions
from .document import Document, load_project
from .map_transfer import changed_cells, transfer_changes
from .maps import Axis, MapDef


@dataclass
class Pair:
    source: MapDef
    cells: list
    destination: int | None = None
    reason: str = "Choose destination"
    selected: bool = False


def _shape(m):
    return m.rows, m.cols


def _signature(m, image):
    # Row-order bytes exclude padding and can match in files with different strides.
    digest = hashlib.blake2b(digest_size=16)
    if not m.column_major and m.stride == m.width * m.cols:
        digest.update(memoryview(image)[m.offset : m.end])
    else:
        for r in range(m.rows):
            if not m.column_major:
                pos = m.cell_offset(r, 0)
                digest.update(image[pos : pos + m.cols * m.width])
            else:
                for c in range(m.cols):
                    pos = m.cell_offset(r, c)
                    digest.update(image[pos : pos + m.width])
    return m.rows, m.cols, m.dtype, m.endian, digest.digest()


def _compatible_units(a, b):
    return (
        not a.unit
        or not b.unit
        or a.unit.strip().casefold() == b.unit.strip().casefold()
    )


def match_maps(source, source_maps, target, target_maps):
    """Resolve each changed map separately. A proposal does not write or add a definition."""
    targets = list(target_maps)
    pairs = []
    for m in source_maps:
        m.validate(len(source.data))
        if source.original[m.offset : m.end] == source.data[m.offset : m.end]:
            continue
        cells = changed_cells(m, source.original, source.data)
        if cells:
            pairs.append(Pair(m, cells))
    names = defaultdict(list)
    for i, m in enumerate(targets):
        names[_shape(m), m.name.strip().casefold()].append(i)
    need_payload = []
    for row in pairs:
        m = row.source
        options = [
            i
            for i in names[_shape(m), m.name.strip().casefold()]
            if _compatible_units(m, targets[i])
        ]
        if len(options) == 1:
            row.destination, row.reason = options[0], "Name and shape"
        else:
            need_payload.append(row)
    shapes = {_shape(row.source) for row in need_payload}
    fingerprints = defaultdict(list)
    for i, m in enumerate(targets):
        if _shape(m) in shapes:
            fingerprints[_signature(m, target.original)].append(i)
    for row in need_payload:
        m = row.source
        choices = [
            i
            for i in fingerprints[_signature(m, source.original)]
            if _compatible_units(m, targets[i])
        ]
        if len(choices) == 1:
            row.destination, row.reason = choices[0], "Matching original cells"
        elif not choices:
            payload = source.original[m.offset : m.end]
            locations = changes.payload_locations(target.original, payload)
            if len(locations) == 1:
                offset = locations[0]
                if any(d.offset == offset and _shape(d) == _shape(m) for d in targets):
                    continue
                synthetic = replace(m, offset=offset, x=Axis(), y=Axis())
                synthetic.validate(len(target.original))
                row.destination, row.reason = (
                    len(targets),
                    "Unique original bytes in image",
                )
                targets.append(synthetic)
    destinations = Counter(
        row.destination for row in pairs if row.destination is not None
    )
    for row in pairs:
        if row.destination is not None:
            row.selected = destinations[row.destination] == 1
            if not row.selected:
                row.reason += " · shared destination"
    return pairs, targets


def transfer_plan(pairs, targets, working, mode):
    writes = []
    skipped_zero = 0
    for row in pairs:
        if not row.selected:
            continue
        if row.destination is None:
            raise ValueError(f"{row.source.name} has no destination")
        destination = targets[row.destination]
        if _shape(row.source) != _shape(destination):
            raise ValueError(
                f"Different table dimensions for {row.source.name} and {destination.name}"
            )
        result = transfer_changes(row.cells, destination, working, mode)
        writes.extend(result.writes)
        skipped_zero += result.zero_base
    writes.sort(key=lambda e: e[0])
    for (offset, data), (next_offset, _) in zip(writes, writes[1:]):
        if offset + len(data) > next_offset:
            raise ValueError(
                f"Selected destination maps overlap at 0x{next_offset:X}. Choose one mapping for those cells."
            )
    return writes, skipped_zero


class PairModel(QAbstractTableModel):
    headings = (
        "Use",
        "Changed donor map",
        "Source offset",
        "Shape",
        "Cells",
        "Destination",
        "Match",
    )

    def __init__(self, pairs, targets):
        super().__init__()
        self.pairs, self.targets = pairs, targets

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.pairs)

    def columnCount(self, parent=QModelIndex()):
        return len(self.headings)

    def headerData(self, section, orientation, role):
        if (
            orientation == Qt.Orientation.Horizontal
            and role == Qt.ItemDataRole.DisplayRole
        ):
            return self.headings[section]

    def flags(self, index):
        flags = super().flags(index)
        if (
            index.isValid()
            and index.column() == 0
            and self.pairs[index.row()].destination is not None
        ):
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def data(self, index, role):
        if not index.isValid():
            return None
        row = self.pairs[index.row()]
        src, col = row.source, index.column()
        if (
            role == Qt.ItemDataRole.CheckStateRole
            and col == 0
            and row.destination is not None
        ):
            return Qt.CheckState.Checked if row.selected else Qt.CheckState.Unchecked
        if role == Qt.ItemDataRole.DisplayRole:
            target = (
                self.targets[row.destination] if row.destination is not None else None
            )
            label = f"{target.name}  ·  0x{target.offset:X}" if target else "—"
            return (
                "",
                src.name,
                f"0x{src.offset:X}",
                f"{src.rows} × {src.cols}",
                str(len(row.cells)),
                label,
                row.reason,
            )[col]

    def setData(self, index, value, role):
        if (
            role != Qt.ItemDataRole.CheckStateRole
            or not index.isValid()
            or index.column() != 0
        ):
            return False
        row = self.pairs[index.row()]
        if row.destination is None:
            return False
        row.selected = Qt.CheckState(value) == Qt.CheckState.Checked
        self.dataChanged.emit(index, index)
        return True


class MapImportDialog(QDialog):
    def __init__(self, parent, pairs, targets, working, source_name, notes=()):
        super().__init__(parent)
        self.pairs, self.targets, self.working = pairs, targets, working
        self.setWindowTitle("Import changed maps")
        self.resize(990, 650)
        form = QVBoxLayout(self)
        heading = QLabel(f"{source_name}  ·  {len(pairs):,} changed donor maps")
        heading.setTextFormat(Qt.TextFormat.PlainText)
        form.addWidget(heading)
        self.model = PairModel(pairs, targets)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        for i, width in enumerate((40, 195, 110, 75, 58, 240)):
            self.table.setColumnWidth(i, width)
        form.addWidget(self.table, 2)
        controls = QFormLayout()
        self.target_choice, self.mode = QComboBox(), QComboBox()
        self.target_choice.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.mode.addItem("Copy modified physical value", "absolute")
        self.mode.addItem("Add physical difference", "delta")
        self.mode.addItem("Apply percentage change", "percent")
        controls.addRow("Destination for highlighted donor", self.target_choice)
        controls.addRow("Transfer for selected maps", self.mode)
        form.addLayout(controls)
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setMaximumBlockCount(40)
        form.addWidget(self.details, 1)
        if notes:
            messages = QPlainTextEdit(readOnly=True)
            messages.setMaximumHeight(65)
            messages.setPlainText("\n".join(notes))
            form.addWidget(messages)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setTextFormat(Qt.TextFormat.PlainText)
        form.addWidget(self.summary)
        bar = QHBoxLayout()
        for label, yes in (("Select matched", True), ("Clear selection", False)):
            button = QPushButton(label)
            button.clicked.connect(lambda _, value=yes: self.select(value))
            bar.addWidget(button)
        bar.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply = buttons.addButton(
            "Apply selected maps", QDialogButtonBox.ButtonRole.AcceptRole
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        bar.addWidget(buttons)
        form.addLayout(bar)
        self.model.dataChanged.connect(self.update_preview)
        self.mode.currentIndexChanged.connect(self.update_preview)
        self.table.selectionModel().currentRowChanged.connect(self.select_donor)
        self.target_choice.activated.connect(self.assign)
        self.table.selectRow(0)
        self.update_preview()

    def select(self, on):
        for row in self.pairs:
            row.selected = on and row.destination is not None
        self.model.dataChanged.emit(
            self.model.index(0, 0), self.model.index(len(self.pairs) - 1, 0)
        )

    def select_donor(self, index, *_):
        if not index.isValid():
            return
        row = self.pairs[index.row()]
        self.target_choice.clear()
        self.target_choice.addItem("Choose a destination…", None)
        for i, m in enumerate(self.targets):
            if _shape(m) == _shape(row.source):
                self.target_choice.addItem(
                    f"{m.name}   ·   0x{m.offset:X}   ·   {m.unit or 'raw'}", i
                )
        self.target_choice.setCurrentIndex(
            max(0, self.target_choice.findData(row.destination))
        )
        self.show_details()

    def assign(self, index):
        row_index = self.table.currentIndex().row()
        if row_index < 0:
            return
        row = self.pairs[row_index]
        row.destination = self.target_choice.itemData(index)
        row.reason = (
            "Manual selection" if row.destination is not None else "Choose destination"
        )
        row.selected = row.destination is not None
        self.model.dataChanged.emit(
            self.model.index(row_index, 0), self.model.index(row_index, 6)
        )

    def show_details(self):
        index = self.table.currentIndex().row()
        if index < 0:
            return
        row = self.pairs[index]
        if row.destination is None:
            self.details.setPlainText(
                "Choose an existing destination map with the same row and column counts."
            )
            return
        dst = self.targets[row.destination]
        src = row.source
        lines = [
            f"Cell positions follow row and column indices.  {src.unit or 'raw'} → {dst.unit or 'raw'}",
            "Row, column    ·    Donor original → modified    ·    Destination current → result",
        ]
        for cell in row.cells[:20]:
            r, c, before, after = cell
            current = dst.value(self.working, r, c)
            try:
                result = transfer_changes(
                    [cell], dst, self.working, self.mode.currentData()
                )
                if result.zero_base:
                    value = "skipped (zero donor base)"
                elif result.writes:
                    from .maps import CODECS

                    raw = CODECS[dst.dtype, dst.endian].unpack(result.writes[0][1])[0]
                    value = dst.physical(raw)
                else:
                    value = current
            except (ValueError, ArithmeticError) as error:
                value = str(error)
            lines.append(
                f"{r + 1}, {c + 1}     {before} → {after}     {current} → {value}"
            )
        if len(row.cells) > 20:
            lines.append(f"Showing 20 of {len(row.cells):,} changed cells.")
        self.details.setPlainText("\n".join(lines))

    def update_preview(self, *_):
        self.show_details()
        try:
            writes, zeros = transfer_plan(
                self.pairs, self.targets, self.working, self.mode.currentData()
            )
            n = sum(row.selected for row in self.pairs)
            message = f"{n:,} selected maps  ·  {len(writes):,} destination cell edits"
            if zeros:
                message += (
                    f"  ·  {zeros:,} undefined percentages skipped (zero donor base)"
                )
        except (ValueError, ArithmeticError) as error:
            writes, message = [], str(error)
        self.summary.setText(message)
        self.apply.setEnabled(bool(writes))


def read_donor(parent, path):
    if path.suffix.lower() == ".tbproj":
        doc, definitions = load_project(path)
        return doc, [MapDef.from_dict(d) for d in definitions], []
    labels, original = changes.ols_versions(path)
    if len(labels) < 2:
        raise ValueError("This OLS project has only one firmware version")
    preferred = next(i for i in range(len(labels)) if i != original)
    version = _version(parent, labels, preferred, "Choose modified donor version")
    if version is None:
        return None
    settings = QDialog(parent)
    settings.setWindowTitle("Donor map definitions")
    form = QFormLayout(settings)
    base = QLineEdit("0x0")
    kind, endian = QComboBox(), QComboBox()
    kind.addItems(["Unsigned integer", "Signed integer", "Floating point"])
    endian.addItems(["little", "big"])
    form.addRow("Address at offset zero (0 uses project segment)", base)
    form.addRow("Field type if unspecified", kind)
    form.addRow("Byte order if unspecified", endian)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(settings.accept)
    buttons.rejected.connect(settings.reject)
    form.addRow(buttons)
    if not settings.exec():
        return None
    ori = changes.ols_image(path, original)
    modified = changes.ols_image(path, version)
    doc = Document(ori, path.name)
    if len(modified) != len(ori):
        raise ValueError("Donor version sizes differ")
    doc.data[:] = modified
    definitions = load_definitions(
        path,
        ori,
        int(base.text().strip(), 0),
        default_dtype=("u16", "i16", "f32")[kind.currentIndex()],
        default_endian=endian.currentText(),
    )
    return doc, definitions.maps, definitions.warnings


def import_map_changes(parent, doc, target_maps):
    name, _ = QFileDialog.getOpenFileName(
        parent, "Select a donor project", "", "Projects with maps (*.tbproj *.ols)"
    )
    if not name:
        return False
    try:
        source = read_donor(parent, Path(name))
        if source is None:
            return False
        donor, maps, notes = source
        if not maps:
            raise ValueError(
                "The donor has no readable map definitions.\n" + "\n".join(notes[:6])
            )
        pairs, targets = match_maps(donor, maps, doc, target_maps)
        if not pairs:
            QMessageBox.information(
                parent,
                "Import changed maps",
                "The donor contains no changed map cells.",
            )
            return False
        revision = doc.revision
        dialog = MapImportDialog(
            parent, pairs, targets, bytes(doc.data), Path(name).name, notes
        )
        if not dialog.exec():
            return False
        if revision != doc.revision:
            raise ValueError(
                "The destination changed after preview. Reopen this import."
            )
        writes, _ = transfer_plan(pairs, targets, doc.data, dialog.mode.currentData())
        return doc.apply_writes(writes, "Import changed maps")
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        ArithmeticError,
        RuntimeError,
    ) as error:
        QMessageBox.warning(parent, "Import changed maps", str(error))
        return False
