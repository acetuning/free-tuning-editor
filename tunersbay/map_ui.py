"""Native table, curve and surface editor sharing a single binary-backed map."""

from decimal import Decimal

from PySide6.QtCore import (
    QAbstractTableModel,
    QItemSelectionModel,
    QRect,
    Qt,
    Signal,
)
from PySide6.QtGui import QAction, QColor, QFontDatabase, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QSpinBox,
    QSplitter,
    QStyle,
    QTableView,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .map_interpolation import interpolate_selection
from .map_plot import MapPlot
from .maps import display_value


class MapHeader(QHeaderView):
    """Highlight sections from the selection rectangles, without walking every cell."""

    def __init__(self, orientation, parent):
        super().__init__(orientation, parent)
        self.setSectionsClickable(True)
        self.setHighlightSections(False)

    def initStyleOptionForIndex(self, option, section):
        super().initStyleOptionForIndex(option, section)
        selection = self.parentWidget().selectionModel()
        if selection is None:
            return
        horizontal = self.orientation() == Qt.Orientation.Horizontal
        for area in selection.selection():
            if horizontal:
                touches = area.left() <= section <= area.right()
                full = area.height() == self.model().rowCount()
            else:
                touches = area.top() <= section <= area.bottom()
                full = area.width() == self.model().columnCount()
            if touches:
                option.state |= QStyle.StateFlag.State_On
                if full:
                    option.state |= QStyle.StateFlag.State_Sunken


class MapTableView(QTableView):
    def __init__(self):
        super().__init__()
        self.setHorizontalHeader(MapHeader(Qt.Orientation.Horizontal, self))
        self.setVerticalHeader(MapHeader(Qt.Orientation.Vertical, self))

    def setModel(self, model):
        super().setModel(model)
        if model is None:
            return
        # Native header styles also inspect their *neighbors'* full selection
        # even with highlightSections disabled. Keep that internal probe empty.
        # QTableView still owns the actual selection and handles header clicks.
        for header in (self.horizontalHeader(), self.verticalHeader()):
            header.setSelectionModel(QItemSelectionModel(model, header))
            self.selectionModel().selectionChanged.connect(header.viewport().update)


class MapTable(QAbstractTableModel):
    editRequested = Signal(int, bytes)
    invalidInput = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.definition = self.image = self.original = None

    def assign(self, definition, image, original):
        self.beginResetModel()
        self.definition, self.image, self.original = definition, image, original
        self.endResetModel()

    def rowCount(self, parent=None):
        return (
            self.definition.rows
            if self.definition and (parent is None or not parent.isValid())
            else 0
        )

    def columnCount(self, parent=None):
        return (
            self.definition.cols
            if self.definition and (parent is None or not parent.isValid())
            else 0
        )

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid() or self.definition is None:
            return None
        row, col = index.row(), index.column()
        d = self.definition
        if role == Qt.ItemDataRole.DisplayRole:
            return display_value(d.value(self.image, row, col))
        if role == Qt.ItemDataRole.EditRole:
            # Preserve the precision of the original value when an editor opens.
            return str(d.value(self.image, row, col))
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        if role == Qt.ItemDataRole.ToolTipRole:
            before = (
                f"\nOriginal {display_value(d.value(self.original, row, col))}"
                if self.original is not None
                else ""
            )
            return f"0x{d.cell_offset(row, col):X}\nRaw {d.raw(self.image, row, col)}{before}"
        if role == Qt.ItemDataRole.BackgroundRole and self.original is not None:
            start = d.cell_offset(row, col)
            if (
                self.image[start : start + d.width]
                != self.original[start : start + d.width]
            ):
                return QColor(208, 151, 38, 77)
        return None

    def headerData(self, section, orientation, role):
        if self.definition is not None:
            horizontal = orientation == Qt.Orientation.Horizontal
            axis = self.definition.x if horizontal else self.definition.y
            if role == Qt.ItemDataRole.DisplayRole:
                return display_value(axis.value(self.image, section))
            if role == Qt.ItemDataRole.ToolTipRole:
                return axis.label or ("X index" if horizontal else "Y index")
        return super().headerData(section, orientation, role)

    def flags(self, index):
        flags = super().flags(index)
        return flags | Qt.ItemFlag.ItemIsEditable if index.isValid() else flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if not index.isValid() or role != Qt.ItemDataRole.EditRole:
            return False
        d = self.definition
        try:
            old = d.value(self.image, index.row(), index.column())
            if str(old) == str(value):
                return True
            encoded = d.encode(value)
        except (ValueError, ArithmeticError) as exc:
            self.invalidInput.emit(str(exc))
            return False
        self.editRequested.emit(d.cell_offset(index.row(), index.column()), encoded)
        self.dataChanged.emit(index, index)
        return True

    def refresh(self):
        if self.definition:
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(self.rowCount() - 1, self.columnCount() - 1),
            )
            self.headerDataChanged.emit(
                Qt.Orientation.Horizontal, 0, self.columnCount() - 1
            )
            self.headerDataChanged.emit(Qt.Orientation.Vertical, 0, self.rowCount() - 1)


class MapEditor(QWidget):
    editRequested = Signal(int, bytes)
    editBatchRequested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        self.tabs = QTabWidget()
        box.addWidget(self.tabs)
        self.table = MapTableView()
        self.model = MapTable(self)
        self.table.setModel(self.model)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ContiguousSelection)
        self.table.setAlternatingRowColors(True)
        self.table.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Interactive
        )
        self.table.horizontalHeader().setDefaultSectionSize(82)
        self.table.verticalHeader().setDefaultSectionSize(25)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed
            | QAbstractItemView.EditTrigger.AnyKeyPressed
        )
        self.preview = MapPlot(surface=True)
        self.preview.setMinimumHeight(140)
        splitter = QSplitter(Qt.Orientation.Vertical)
        splitter.addWidget(self.table)
        splitter.addWidget(self.preview)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([325, 225])
        self.tabs.addTab(splitter, "Table")
        self.edit_menu = QMenu(self.table)
        edit_button = QToolButton()
        edit_button.setText("Edit cells")
        edit_button.setMenu(self.edit_menu)
        edit_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.tabs.setCornerWidget(edit_button)
        curve_tab = QWidget()
        curve_box = QVBoxLayout(curve_tab)
        curve_box.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        self.slice_label = QLabel("Row")
        controls.addWidget(self.slice_label)
        self.slice = QSpinBox()
        self.slice.setRange(1, 1)
        controls.addWidget(self.slice)
        self.slice_value = QLabel()
        controls.addWidget(self.slice_value)
        controls.addStretch()
        curve_box.addLayout(controls)
        self.curve, self.surface = MapPlot(), MapPlot(surface=True)
        curve_box.addWidget(self.curve, 1)
        self.tabs.addTab(curve_tab, "2D Curve")
        self.tabs.addTab(self.surface, "3D Surface")
        self.status = QLabel()
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        box.addWidget(self.status)
        self.model.editRequested.connect(self.editRequested)
        self.model.invalidInput.connect(self.status.setText)
        self.table.selectionModel().currentChanged.connect(self._selection)
        self.slice.valueChanged.connect(self._slice_changed)
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.ActionsContextMenu)
        for text, shortcut, slot in (
            ("Copy values", QKeySequence.StandardKey.Copy, self.copy),
            ("Paste values", QKeySequence.StandardKey.Paste, self.paste),
            ("Set selection…", None, lambda: self.modify("set")),
            ("Add to selection…", None, lambda: self.modify("add")),
            ("Scale selection by percent…", None, lambda: self.modify("percent")),
            ("Multiply selection…", None, lambda: self.modify("multiply")),
            ("Divide selection…", None, lambda: self.modify("divide")),
            ("Limit selection to range…", None, lambda: self.modify("clamp")),
            ("Interpolate selection…", QKeySequence("I"), self.interpolate),
            ("Restore selection from original", None, self.restore),
        ):
            action = QAction(text, self.table)
            if shortcut:
                action.setShortcut(shortcut)
                action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
            action.triggered.connect(slot)
            self.table.addAction(action)
            self.edit_menu.addAction(action)

    def keyPressEvent(self, event):
        if self.tabs.currentWidget() is self.surface and self.surface.zoom_from_key(
            event
        ):
            return
        super().keyPressEvent(event)

    def set_map(self, definition, image, original=None):
        if definition:
            definition.validate(len(image))
            if original is not None and len(original) != len(image):
                raise ValueError("The original and working image sizes differ")
        self.model.assign(definition, image, original)
        self.curve.set_map(definition, image, original)
        self.surface.set_map(definition, image, original)
        self.preview.set_map(definition, image, original)
        self.slice.setRange(
            1, definition.rows if definition and definition.cols > 1 else 1
        )
        self.slice.setValue(1)
        self._slice_changed(1)
        if definition:
            self.table.setCurrentIndex(self.model.index(0, 0))
        else:
            self.status.clear()

    def refresh(self):
        self.model.refresh()
        self.curve.invalidate()
        self.surface.invalidate()
        self.preview.invalidate()
        self._slice_changed(self.slice.value())
        self._selection(self.table.currentIndex())

    def _slice_changed(self, value):
        self.curve.slice_index = value - 1
        self.preview.slice_index = value - 1
        self.curve.update()
        d = self.model.definition
        if d and d.cols > 1:
            val = d.y.value(self.model.image, value - 1)
            self.slice_value.setText(f"{d.y.label or 'Y'} = {display_value(val)}")
        else:
            self.slice_value.clear()

    def _selection(self, index, *_):
        d = self.model.definition
        if not d or not index.isValid():
            return
        r, c = index.row(), index.column()
        for plot in (self.curve, self.surface, self.preview):
            plot.select_cell(r, c)
        if d.cols > 1:
            self.slice.setValue(r + 1)
        value = display_value(d.value(self.model.image, r, c))
        self.status.setText(
            f"0x{d.cell_offset(r, c):X}   ·   {d.x.label or 'X'} = "
            f"{display_value(d.x.value(self.model.image, c))}   ·   {d.y.label or 'Y'} = "
            f"{display_value(d.y.value(self.model.image, r))}   ·   {value} {d.unit}"
        )

    def _rect(self):
        ranges = self.table.selectionModel().selection()
        if not ranges:
            return None
        selected = ranges.first()
        if not selected.isValid():
            return None
        # Capture coordinates while the owning QItemSelection is alive.
        return QRect(
            selected.left(), selected.top(), selected.width(), selected.height()
        )

    def copy(self):
        rect = self._rect()
        if rect is None:
            return
        d = self.model.definition
        text = "\n".join(
            "\t".join(
                str(d.value(self.model.image, r, c))
                for c in range(rect.left(), rect.right() + 1)
            )
            for r in range(rect.top(), rect.bottom() + 1)
        )
        QApplication.clipboard().setText(text)

    def paste(self):
        d = self.model.definition
        index = self.table.currentIndex()
        if not d or not index.isValid():
            return
        lines = [
            line.split("\t") for line in QApplication.clipboard().text().splitlines()
        ]
        if not lines:
            return
        rect = self._rect()
        top, left = (rect.top(), rect.left()) if rect else (index.row(), index.column())
        try:
            if len({len(line) for line in lines}) != 1:
                raise ValueError("Paste a rectangular block of tab-separated values")
            if top + len(lines) > d.rows or left + len(lines[0]) > d.cols:
                raise ValueError("Pasted cells extend outside the map")
            writes = [
                (d.cell_offset(top + r, left + c), d.encode(val))
                for r, line in enumerate(lines)
                for c, val in enumerate(line)
            ]
        except (ValueError, ArithmeticError) as exc:
            self.status.setText(str(exc))
            return
        self.editBatchRequested.emit(writes)

    def modify(self, mode):
        rect, d = self._rect(), self.model.definition
        if rect is None or d is None:
            return
        label = {
            "set": "New physical value",
            "add": "Value to add",
            "percent": "Percent change (10 = add 10%)",
            "multiply": "Multiplier",
            "divide": "Divisor",
            "clamp": "Minimum, maximum",
        }[mode]
        answer, ok = QInputDialog.getText(self, "Change selected cells", label)
        if not ok:
            return
        try:
            if mode == "clamp":
                bounds = [Decimal(s.strip()) for s in answer.split(",")]
                if len(bounds) != 2 or bounds[0] > bounds[1]:
                    raise ValueError("Enter an ordered minimum and maximum")
            else:
                operand = Decimal(answer.strip())
                if mode == "divide" and not operand:
                    raise ValueError("Divisor must be nonzero")
            writes = []
            for r in range(rect.top(), rect.bottom() + 1):
                for c in range(rect.left(), rect.right() + 1):
                    original = Decimal(str(d.value(self.model.image, r, c)))
                    if mode == "add":
                        value = original + operand
                    elif mode == "percent":
                        value = original * (1 + operand / 100)
                    elif mode == "multiply":
                        value = original * operand
                    elif mode == "divide":
                        value = original / operand
                    elif mode == "clamp":
                        value = min(bounds[1], max(bounds[0], original))
                    else:
                        value = operand
                    writes.append((d.cell_offset(r, c), d.encode(value)))
        except (ValueError, ArithmeticError) as exc:
            self.status.setText(f"Cannot apply change: {exc}")
            return
        self.editBatchRequested.emit(writes)

    def interpolate(self):
        rect, d = self._rect(), self.model.definition
        if rect is None or d is None:
            return
        try:
            edits = interpolate_selection(self, d, self.model.image, rect)
        except ValueError as error:
            self.status.setText(str(error))
            return
        if edits:
            self.editBatchRequested.emit(edits)

    def restore(self):
        rect, d = self._rect(), self.model.definition
        original = self.model.original
        if rect is None or d is None or original is None:
            return
        writes = []
        for r in range(rect.top(), rect.bottom() + 1):
            for c in range(rect.left(), rect.right() + 1):
                start = d.cell_offset(r, c)
                writes.append((start, bytes(original[start : start + d.width])))
        self.editBatchRequested.emit(writes)
