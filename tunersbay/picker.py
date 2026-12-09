"""Review recognized or imported maps, including a preview of their decoded cells."""

from PySide6.QtCore import QAbstractTableModel, QModelIndex, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableView,
    QVBoxLayout,
)
from .maps import display_value


class MapListModel(QAbstractTableModel):
    def __init__(self, maps, scores=None):
        super().__init__()
        self.maps = maps
        self.scores = scores
        self.indices = list(range(len(maps)))
        self.checked = set()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.indices)

    def columnCount(self, parent=QModelIndex()):
        return 5 if self.scores is not None else 4

    def headerData(self, section, orientation, role):
        if (
            role == Qt.ItemDataRole.DisplayRole
            and orientation == Qt.Orientation.Horizontal
        ):
            return ("Map", "Offset", "Size", "Type", "Score")[section]
        return None

    def data(self, index, role):
        if not index.isValid():
            return None
        i = self.indices[index.row()]
        d = self.maps[i]
        col = index.column()
        if role == Qt.ItemDataRole.CheckStateRole and col == 0:
            return (
                Qt.CheckState.Checked if i in self.checked else Qt.CheckState.Unchecked
            )
        if role == Qt.ItemDataRole.DisplayRole:
            if col == 4:
                return f"{self.scores[i]:.0%}"
            return (d.name, f"0x{d.offset:X}", f"{d.rows} × {d.cols}", d.dtype)[col]
        return None

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsUserCheckable if index.column() == 0 else flags

    def setData(self, index, value, role):
        if role != Qt.ItemDataRole.CheckStateRole or index.column() != 0:
            return False
        i = self.indices[index.row()]
        if Qt.CheckState(value) == Qt.CheckState.Checked:
            self.checked.add(i)
        else:
            self.checked.discard(i)
        self.dataChanged.emit(index, index)
        return True

    def filter(self, text):
        self.beginResetModel()
        query = text.casefold().strip()
        self.indices = [
            i
            for i, d in enumerate(self.maps)
            if query in f"{d.name} 0x{d.offset:X}".casefold()
        ]
        self.endResetModel()


class MapPicker(QDialog):
    def __init__(
        self, title, maps, image, *, scores=None, details=None, warnings=(), parent=None
    ):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(800, 570)
        self.image, self.details = image, details
        self.model = MapListModel(maps, scores)
        form = QVBoxLayout(self)
        self.query = QLineEdit(placeholderText="Filter maps by name or offset")
        form.addWidget(self.query)
        self.table = QTableView()
        self.table.setModel(self.model)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.preview = QPlainTextEdit(readOnly=True)
        split = QSplitter(Qt.Orientation.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.preview)
        split.setSizes([290, 120])
        form.addWidget(split)
        if warnings:
            issues = QPlainTextEdit(readOnly=True)
            issues.setPlainText("\n".join(str(w) for w in warnings))
            issues.setMaximumHeight(76)
            form.addWidget(QLabel("Import notes"))
            form.addWidget(issues)
        row = QHBoxLayout()
        for label, check in [("Select filtered", True), ("Clear filtered", False)]:
            btn = QPushButton(label)
            btn.clicked.connect(lambda _, v=check: self.check_filtered(v))
            row.addWidget(btn)
        self.count = QLabel()
        row.addWidget(self.count)
        row.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.apply = buttons.addButton(
            "Add selected", QDialogButtonBox.ButtonRole.AcceptRole
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        row.addWidget(buttons)
        form.addLayout(row)
        self.query.textChanged.connect(self.filter)
        self.model.dataChanged.connect(self.update_count)
        self.table.selectionModel().currentRowChanged.connect(self.show_preview)
        self.filter("")

    def selection(self):
        return [self.model.maps[i] for i in sorted(self.model.checked)]

    def filter(self, query):
        self.model.filter(query)
        if self.model.indices:
            self.table.selectRow(0)
        else:
            self.preview.clear()
        self.update_count()

    def update_count(self, *_):
        self.count.setText(
            f"{len(self.model.checked):,} selected / {len(self.model.maps):,} maps"
        )
        self.apply.setEnabled(bool(self.model.checked))

    def check_filtered(self, check):
        if check:
            self.model.checked.update(self.model.indices)
        else:
            self.model.checked.difference_update(self.model.indices)
        self.table.viewport().update()
        self.update_count()

    def show_preview(self, current, *_):
        if not current.isValid():
            return
        i = self.model.indices[current.row()]
        d = self.model.maps[i]
        desc = (self.details[i] if self.details else d.description) or d.name
        conversion = (
            f"{d.factor:g} / (raw + {d.reciprocal_shift:g}) + {d.bias:g}"
            if d.reciprocal
            else f"raw × {d.factor:g} + {d.bias:g}"
        )
        lines = [
            desc,
            f"{d.endian}-endian   ·   {conversion}   ·   {d.unit}",
        ]
        for r in range(min(4, d.rows)):
            lines.append(
                "    ".join(
                    display_value(d.value(self.image, r, c))
                    for c in range(min(10, d.cols))
                )
            )
        self.preview.setPlainText("\n".join(lines))
