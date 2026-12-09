"""A nonmodal editor for a saved map or a potential map in the binary view."""

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from .map_dimensions import MapDimensions
from .map_properties import MapPropertiesDialog
from .map_ui import MapEditor


def changed_cell(definition, mask, current, direction):
    """Find a changed cell in file order, excluding bytes between storage rows."""
    d = definition
    forward = direction in ("first", "next")
    low, high = d.offset, d.end
    if current and direction in ("previous", "next"):
        offset = d.cell_offset(*current)
        if forward:
            low = offset + d.width
        else:
            high = offset
    minor_count = d.rows if d.column_major else d.cols
    while low < high:
        hit = (mask.find if forward else mask.rfind)(b"\x01", low, high)
        if hit < 0:
            return None
        major, remainder = divmod(hit - d.offset, d.stride)
        minor = remainder // d.width
        if minor < minor_count:
            return (minor, major) if d.column_major else (major, minor)
        if forward:
            low = d.offset + (major + 1) * d.stride
        else:
            high = d.offset + major * d.stride + minor_count * d.width
    return None


class MapWindow(QDialog):
    applyRequested = Signal()

    def __init__(self, workbench, definition, registered):
        super().__init__(workbench, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.workbench = workbench
        self.document = workbench.doc
        self.base = definition
        self.registered = registered
        self.resize(930, 680)
        layout = QVBoxLayout(self)
        self.dimensions = MapDimensions(definition, self.document.data, self)
        layout.addWidget(self.dimensions)
        self.editor = MapEditor(self)
        layout.addWidget(self.editor, 1)
        controls = QHBoxLayout()
        self.address = QLabel()
        controls.addWidget(self.address)
        controls.addStretch()
        properties = QPushButton("Properties…")
        properties.clicked.connect(self.properties)
        controls.addWidget(properties)
        self.apply_button = QPushButton()
        self.apply_button.clicked.connect(self.applyRequested)
        controls.addWidget(self.apply_button)
        close = QPushButton("Close")
        close.clicked.connect(self.close)
        controls.addWidget(close)
        layout.addLayout(controls)
        for button in (properties, self.apply_button, close):
            button.setAutoDefault(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.dimensions.definitionChanged.connect(self.preview)
        self.dimensions.validityChanged.connect(self.update_controls)
        self.editor.editRequested.connect(
            lambda offset, data: self.document.write(offset, data, "Edit map cell")
        )
        self.editor.editBatchRequested.connect(
            lambda writes: self.document.apply_writes(writes, "Edit map selection")
        )
        for widget in (self.editor.preview, self.editor.curve, self.editor.surface):
            widget.installEventFilter(self)
        table = self.editor.table
        table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        table.customContextMenuRequested.connect(self.table_menu)
        self._shortcuts = {}
        for title, key, callback in (
            ("First changed cell", "E", lambda: self.navigate("first")),
            ("Previous changed cell", "V", lambda: self.navigate("previous")),
            ("Next changed cell", "N", lambda: self.navigate("next")),
            ("Last changed cell", "L", lambda: self.navigate("last")),
            ("Properties…", "Alt+Return", self.properties),
            ("Copy address", "Ctrl+Shift+C", self.copy_address),
            ("Show differences in hexdump", "U", self.show_differences),
            ("More columns", "M", lambda: self.dimensions.nudge(1, 0)),
            ("Less columns", "W", lambda: self.dimensions.nudge(-1, 0)),
            ("Undo", QKeySequence.StandardKey.Undo, self.document.undo),
            ("Redo", QKeySequence.StandardKey.Redo, self.document.redo),
        ):
            action = QAction(title, self)
            action.setShortcut(QKeySequence(key))
            if isinstance(key, str) and len(key) == 1:
                action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
                for target in (
                    table,
                    self.editor.preview,
                    self.editor.curve,
                    self.editor.surface,
                ):
                    target.addAction(action)
            action.triggered.connect(
                lambda checked=False, fn=callback: self._invoke(fn)
            )
            self.addAction(action)
            self._shortcuts[title] = action
        self.preview(definition)

    def _invoke(self, fn):
        if self.workbench.finish_edit():
            fn()

    def update_controls(self, *_):
        d = self.dimensions.definition
        self.apply_button.setText("Apply definition" if self.registered else "Add map")
        self.apply_button.setEnabled(
            self.dimensions.valid and (not self.registered or self.base != d)
        )
        self.editor.setEnabled(self.dimensions.valid)

    def preview(self, definition):
        self.editor.set_map(definition, self.document.data, self.document.original)
        self.setWindowTitle(f"{definition.name} — Tuner'sBay")
        self.address.setText(f"0x{definition.offset:08X} – 0x{definition.end - 1:08X}")
        self.update_controls()

    def properties(self):
        dialog = MapPropertiesDialog(
            self.dimensions.definition, self.document.data, self
        )
        if dialog.exec():
            self.dimensions.set_initial(dialog.definition)
            self.preview(dialog.definition)

    def copy_address(self):
        d = self.dimensions.definition
        index = self.editor.table.currentIndex()
        offset = (
            d.cell_offset(index.row(), index.column()) if index.isValid() else d.offset
        )
        QApplication.clipboard().setText(f"0x{offset:X}")

    def navigate(self, direction):
        index = self.editor.table.currentIndex()
        current = (index.row(), index.column()) if index.isValid() else None
        cell = changed_cell(
            self.dimensions.definition,
            self.workbench.hex.overview_data.change_mask(),
            current,
            direction,
        )
        if cell is None:
            self.editor.status.setText("No changed cell in this direction.")
            return
        self.editor.tabs.setCurrentIndex(0)
        index = self.editor.model.index(*cell)
        self.editor.table.setCurrentIndex(index)
        self.editor.table.scrollTo(index)

    def show_differences(self):
        wb = self.workbench
        wb.tabs.setCurrentWidget(wb.hex)
        wb.hex.source.setCurrentText("Difference")
        d = self.dimensions.definition
        i = self.editor.table.currentIndex()
        address = d.cell_offset(i.row(), i.column()) if i.isValid() else d.offset
        if address % wb.hex.model.width:
            wb.hex.bits.setCurrentIndex(0)
        wb.hex.goto(address)
        wb.raise_()
        wb.activateWindow()
        wb.hex.table.setFocus()

    def table_menu(self, point):
        from .selection_menu import populate_table_selection

        table = self.editor.table
        index = table.indexAt(point)
        if index.isValid() and not table.selectionModel().isSelected(index):
            table.setCurrentIndex(index)
        menu = QMenu(self)
        menu.addAction(self._shortcuts["Copy address"])
        menu.addActions(self.editor.edit_menu.actions())
        menu.addSeparator()
        populate_table_selection(menu.addMenu("Selection"), table)
        nav = menu.addMenu("Navigation")
        nav.addAction(self._shortcuts["Show differences in hexdump"])
        nav.addSeparator()
        for title in (
            "First changed cell",
            "Previous changed cell",
            "Next changed cell",
            "Last changed cell",
        ):
            nav.addAction(self._shortcuts[title])
        menu.addAction(
            "Find similar maps…",
            lambda: self.workbench.find_similar(self.dimensions.definition),
        )
        menu.addAction(self._shortcuts["Properties…"])
        menu.exec(table.viewport().mapToGlobal(point))

    def resize_key(self, event):
        if event.modifiers() != Qt.KeyboardModifier.NoModifier:
            return False
        delta = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Down: (0, -1),
            Qt.Key.Key_Up: (0, 1),
        }.get(event.key())
        if delta:
            self.dimensions.nudge(*delta)
            event.accept()
            return True
        return False

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.KeyPress and self.resize_key(event):
            return True
        return super().eventFilter(obj, event)

    def keyPressEvent(self, event):
        if self.focusWidget() is self and self.resize_key(event):
            return
        super().keyPressEvent(event)
