"""Browse and use personal map definitions stored on this computer."""

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from .map_database import (
    DATABASE_ERRORS,
    DATABASE_FILENAME,
    MapDatabase,
    set_database_folder,
)


class MapDatabaseDialog(QDialog):
    libraryChanged = Signal()

    def __init__(self, parent, database, original, source, maps=(), current=None):
        super().__init__(parent)
        self.setWindowTitle("Local map database")
        self.resize(780, 470)
        self.db = database if isinstance(database, MapDatabase) else None
        path = self.db.path if self.db is not None else Path(database)
        self.original = original
        self.source = source
        self.result_definition = None
        self.busy = False
        self.closed = False
        self.entries = []
        layout = QVBoxLayout(self)
        location = QHBoxLayout()
        self.path_display = QLineEdit(str(path))
        self.path_display.setReadOnly(True)
        self.path_display.setAccessibleName("Current map database path")
        self.folder_button = QPushButton("Database folder…")
        self.folder_button.clicked.connect(self.choose_folder)
        location.addWidget(self.path_display, 1)
        location.addWidget(self.folder_button)
        layout.addLayout(location)
        source_line = QHBoxLayout()
        source_line.addWidget(QLabel("Map to save"))
        self.source_map = QComboBox()
        definitions = list(maps)
        if current is not None and current not in definitions:
            definitions.append(current)
        for definition in definitions:
            self.source_map.addItem(
                f"{definition.name}   ·   0x{definition.offset:X}", definition
            )
        if current is not None:
            self.source_map.setCurrentIndex(definitions.index(current))
        source_line.addWidget(self.source_map, 1)
        self.save_button = QPushButton("Save definition")
        self.save_button.setEnabled(bool(definitions))
        self.save_button.clicked.connect(self.save)
        source_line.addWidget(self.save_button)
        layout.addLayout(source_line)
        self.search = QLineEdit()
        self.search.setPlaceholderText(
            "Search by map name, unit, dimensions, offset or source file"
        )
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.filter)
        layout.addWidget(self.search)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(
            ["Map", "Shape", "Source offset", "Unit", "Source file"]
        )
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(
            0, QHeaderView.ResizeMode.Stretch
        )
        self.table.horizontalHeader().setSectionResizeMode(
            4, QHeaderView.ResizeMode.Stretch
        )
        self.table.itemSelectionChanged.connect(self.show_entry)
        self.table.doubleClicked.connect(self.use)
        layout.addWidget(self.table)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        self.message = QLabel()
        self.message.setWordWrap(True)
        layout.addWidget(self.message)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.use_button = buttons.addButton(
            "Use in this project", QDialogButtonBox.ButtonRole.ActionRole
        )
        self.use_button.clicked.connect(self.use)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        try:
            if self.db is None:
                self.db = MapDatabase(path)
            self.reload()
        except DATABASE_ERRORS as error:
            self.db = None
            self.save_button.setEnabled(False)
            self.use_button.setEnabled(False)
            self.message.setText(str(error))

    def choose_folder(self):
        if self.busy:
            return
        folder = QFileDialog.getExistingDirectory(
            self, "Database folder", str(Path(self.path_display.text()).parent)
        )
        if not folder:
            return
        try:
            new = MapDatabase(Path(folder).resolve() / DATABASE_FILENAME)
            entries = new.entries()
            set_database_folder(folder)
        except DATABASE_ERRORS as error:
            self.message.setText(str(error))
            return
        self.db = new
        self.path_display.setText(str(new.path))
        self.path_display.setCursorPosition(0)
        self.save_button.setEnabled(self.source_map.count() > 0)
        self.search.clear()
        self.reload(entries=entries)
        self.libraryChanged.emit()

    def reload(self, preferred=None, entries=None):
        self.entries = self.db.entries() if entries is None else entries
        self.table.setRowCount(len(self.entries))
        for row, entry in enumerate(self.entries):
            d = entry.definition
            for col, value in enumerate(
                (d.name, f"{d.rows}×{d.cols}", f"0x{d.offset:X}", d.unit, entry.source)
            ):
                self.table.setItem(row, col, QTableWidgetItem(value))
        self.filter()
        if preferred is not None:
            for row, entry in enumerate(self.entries):
                if entry.rowid == preferred and not self.table.isRowHidden(row):
                    self.table.selectRow(row)
                    break
        self.show_entry()

    def filter(self, *_):
        words = self.search.text().casefold().replace("×", "x").split()
        selected = self.table.currentRow()
        first = None
        for row, entry in enumerate(self.entries):
            d = entry.definition
            text = f"{d.name} {d.unit} {d.rows}x{d.cols} 0x{d.offset:x} {entry.source} {d.description}".casefold()
            hidden = any(word not in text for word in words)
            self.table.setRowHidden(row, hidden)
            if not hidden and first is None:
                first = row
        if first is None:
            self.table.clearSelection()
        elif (
            selected < 0
            or self.table.isRowHidden(selected)
            or not self.table.selectedItems()
        ):
            self.table.selectRow(first)
        self.show_entry()

    def selected(self):
        row = self.table.currentRow()
        if row >= 0 and not self.table.isRowHidden(row) and self.table.selectedItems():
            return self.entries[row]
        return None

    def show_entry(self):
        entry = self.selected()
        self.use_button.setEnabled(
            not self.busy and entry is not None and bool(self.original)
        )
        if entry is None:
            self.detail.setText(
                "Select a matching database entry."
                if self.entries
                else "Save a map to reuse its name, axes and scaling in another project."
            )
        else:
            d = entry.definition
            scale = "reciprocal" if d.reciprocal else "linear"
            self.detail.setText(
                f"{d.dtype} {d.endian}-endian · {scale} scale {d.factor:g}, offset {d.bias:g}"
                f"   |   X: {d.x.label or 'index'}   |   Y: {d.y.label or 'index'}"
                + (f"\n{d.description}" if d.description else "")
            )
        self.message.clear()

    def done(self, result):
        self.closed = True
        super().done(result)

    def background(self, title, operation, apply):
        if self.busy or self.closed:
            return
        self.busy = True
        self.folder_button.setEnabled(False)
        self.save_button.setEnabled(False)
        self.use_button.setEnabled(False)
        self.table.setEnabled(False)
        self.search.setEnabled(False)
        self.source_map.setEnabled(False)
        self.message.setText(title)

        def finish(result=None, error=None):
            if self.closed:
                return
            self.busy = False
            self.folder_button.setEnabled(True)
            self.table.setEnabled(True)
            self.search.setEnabled(True)
            self.source_map.setEnabled(True)
            self.save_button.setEnabled(self.source_map.count() > 0)
            self.show_entry()
            if error is not None:
                self.message.setText(error)
            else:
                apply(result)

        self.parentWidget().run_task(
            title,
            operation,
            finish,
            check_revision=False,
            on_error=lambda message: finish(error=message),
        )

    def save(self):
        definition = self.source_map.currentData()
        if definition is None:
            return

        def saved(rowid):
            self.search.clear()
            self.reload(rowid)
            self.message.setText(f"Saved {definition.name} on this computer.")
            self.libraryChanged.emit()

        self.background(
            "Saving definition and checking original signatures…",
            lambda: self.db.save(definition, self.original, self.source),
            saved,
        )

    def use(self, *_):
        entry = self.selected()
        if entry is None:
            return

        def located(definition):
            self.result_definition = definition
            self.accept()

        self.background(
            "Locating the table and axes in this image…",
            lambda: self.db.locate(entry, self.original),
            located,
        )
