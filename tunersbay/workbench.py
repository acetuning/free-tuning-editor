import json
import sys
from bisect import bisect_left, bisect_right
from pathlib import Path

from PySide6.QtCore import (
    QAbstractListModel,
    QModelIndex,
    QObject,
    QRunnable,
    QSortFilterProxyModel,
    Qt,
    QThreadPool,
    QUrl,
    Signal,
    Slot,
)
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListView,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTabWidget,
    QTextBrowser,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from . import __version__
from .candidate_gallery import CandidateGallery
from .change_ui import export_patch, open_image, run_import
from .definitions import load_definition_files, load_definitions, save_definitions
from .detection import Candidate, detect_data_areas, detect_maps
from .document import export_binary, load_project, save_project
from .dyno_ui import show_dyno
from .file_waveform import DEFAULT_VISIBLE_SAMPLES
from .hexview import HexView
from .map_database import DATABASE_ERRORS, database_path, recognize_saved
from .map_database_ui import MapDatabaseDialog
from .map_extent import ExtentDialog
from .map_import import import_map_changes
from .map_properties import MapPropertiesDialog
from .map_transfer import copy_map_changes
from .map_ui import MapEditor
from .map_window import MapWindow
from .maps import MapDef
from .picker import MapPicker
from .reference_maps import recognize_reference_maps
from .sample import workshop
from .script_import import import_script
from .similar_maps import similar_maps

PROJECTS = "Editor project (*.tbproj)"
IMAGES = "Images and projects (*.tbproj *.bin *.ori *.mod *.rom *.ols *.hex *.ihex *.ihx *.s19 *.s28 *.s37 *.srec *.srecord *.mot *.s1 *.s2 *.s3);;All files (*)"
DEFINITIONS = "Map definitions (*.kp *.a2l *.asap2 *.dam *.damos *.ols *.json *.csv *.xdf);;All files (*)"


def resource_folder(name):
    source = Path(__file__).resolve().parents[1] / name
    if source.is_dir():
        return source
    return Path(sys.prefix) / "share" / "tunersbay" / name


class MapLibrary(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.maps = ()

    def replace(self, maps):
        self.beginResetModel()
        self.maps = tuple(maps)
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.maps)

    def data(self, index, role):
        if not index.isValid():
            return None
        m = self.maps[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return f"{m.name}\n0x{m.offset:06X}    {m.rows} × {m.cols}    {m.dtype}"
        if role == Qt.ItemDataRole.ToolTipRole:
            return m.description or m.name
        return None


class TaskSignals(QObject):
    finished = Signal(int, object, str)


class Task(QRunnable):
    def __init__(self, number, fn):
        super().__init__()
        self.number, self.fn = number, fn
        self.signals = TaskSignals()

    def run(self):
        try:
            self.signals.finished.emit(self.number, self.fn(), "")
        except Exception as error:
            self.signals.finished.emit(self.number, None, str(error))


def form_dialog(parent, title, entries):
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QFormLayout(dialog)
    for label, field in entries:
        layout.addRow(label, field)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    return dialog.exec() == QDialog.DialogCode.Accepted


class Workbench(QMainWindow):
    def __init__(self):
        super().__init__()
        self.resize(1680, 1050)
        self.setMinimumSize(820, 540)
        self.setAcceptDrops(True)
        self.doc = self.path = None
        self.maps = ()
        self.map_windows = []
        self.query = None
        self.last_match = -1
        self.jobs = {}
        self.worker_pool = QThreadPool(self)
        self.job_number = 0
        self.search_key = None
        self.search_failed = False
        self.search_number = 0
        self.hits = None
        self.full_scan = None
        self.structural_hits = None
        self.library_generation = 0
        self.embedded = ()
        self.embedded_message = ""
        self.library = MapLibrary()
        self.proxy = QSortFilterProxyModel(self)
        self.proxy.setSourceModel(self.library)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.list = QListView()
        self.list.setModel(self.proxy)
        self.list.setUniformItemSizes(True)
        self.list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list.setAlternatingRowColors(True)
        self.list.setObjectName("library")
        self.filter = QLineEdit(placeholderText="Filter maps / offset")
        self.filter.setClearButtonEnabled(True)
        self.filter.textChanged.connect(self._filter_library)
        self.library_title = QLabel("Map library")
        self.library_title.setObjectName("paneTitle")
        left = QWidget()
        self.library_pane = left
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 14, 9, 10)
        ll.addWidget(self.library_title)
        ll.addWidget(self.filter)
        ll.addWidget(self.list)
        self.hex = HexView()
        self.editor = MapEditor()
        self.gallery = CandidateGallery()
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.addTab(self.editor, "Map editor")
        self.tabs.addTab(self.hex.wave_page, "Binary · 2D")
        self.tabs.addTab(self.hex, "Hexdump")
        self.gallery_tab = self.tabs.addTab(self.gallery, "Potential maps")
        self.heading = QLabel()
        self.heading.setObjectName("heading")
        self.info = QLabel()
        self.info.setObjectName("muted")
        self.property_btn = QPushButton("Properties…")
        self.property_btn.clicked.connect(self.edit_map)
        self.dimensions_btn = QPushButton("Map window / dimensions…")
        self.dimensions_btn.clicked.connect(self.open_current_map_window)
        heading_row = QHBoxLayout()
        heading_row.addWidget(self.heading)
        heading_row.addStretch()
        heading_row.addWidget(self.dimensions_btn)
        heading_row.addWidget(self.property_btn)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(8, 3, 8, 4)
        rl.setSpacing(3)
        rl.addLayout(heading_row)
        rl.addWidget(self.info)
        rl.addWidget(self.tabs)
        split = QSplitter()
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(1, 1)
        split.setSizes([255, 1040])
        self.setCentralWidget(split)
        self.status_text = QLabel()
        self.statusBar().addPermanentWidget(self.status_text)
        self._menus()
        self.list.selectionModel().currentChanged.connect(self._select_map)
        self.list.clicked.connect(lambda _: self.tabs.setCurrentWidget(self.editor))
        self.tabs.currentChanged.connect(self._title)
        self.tabs.currentChanged.connect(self._status)
        self.hex.selectionChanged.connect(self._status)
        self.hex.createRequested.connect(self.create_map)
        self.hex.wave_page.mapOpenRequested.connect(self.open_map_window)
        self.hex.wave_page.mapContextRequested.connect(self.marker_menu)
        self.gallery.addRequested.connect(self.add_candidates)
        self.gallery.locateRequested.connect(self.show_waveform)
        self.gallery.openRequested.connect(self.open_library_map)
        self.hex.model.writeRequested.connect(
            lambda offset, data: self.doc.write(offset, data, "Edit hexdump")
        )
        self.editor.editRequested.connect(
            lambda offset, data: self.doc.write(offset, data, "Edit map cell")
        )
        self.editor.editBatchRequested.connect(
            lambda writes: self.doc.apply_writes(writes, "Edit map selection")
        )
        self.set_document(*workshop())

    def _action(self, menu, title, func, key=None):
        action = QAction(title, self)
        if key:
            action.setShortcut(QKeySequence(key))

        def invoke(_checked=False):
            if self.finish_edit():
                func()

        action.triggered.connect(invoke)
        menu.addAction(action)
        return action

    def _menus(self):
        file = self.menuBar().addMenu("&File")
        open_action = self._action(
            file, "Open…", self.open_dialog, QKeySequence.StandardKey.Open
        )
        self._action(file, "Open teaching project", self.open_workshop)
        file.addSeparator()
        save_action = self._action(
            file, "Save project", self.save, QKeySequence.StandardKey.Save
        )
        self._action(
            file,
            "Save project as…",
            lambda: self.save(True),
            QKeySequence.StandardKey.SaveAs,
        )
        self._action(file, "Export edited binary…", self.export_bin, "Ctrl+E")
        file.addSeparator()
        self._action(file, "Close window", self.close, QKeySequence.StandardKey.Close)
        edit = self.menuBar().addMenu("&Edit")
        self.undo_action = self._action(
            edit, "Undo", lambda: self.doc.undo(), QKeySequence.StandardKey.Undo
        )
        self.redo_action = self._action(
            edit, "Redo", lambda: self.doc.redo(), QKeySequence.StandardKey.Redo
        )
        edit.addSeparator()
        cell_actions = []
        for action in self.editor.edit_menu.actions():
            item = self._action(edit, action.text(), action.trigger)
            cell_actions.append(item)
        edit.aboutToShow.connect(lambda: self.enable_cell_actions(cell_actions))
        view = self.menuBar().addMenu("&View")
        for title, step in (("More columns\tM", 1), ("Less columns\tW", -1)):
            self._action(view, title, lambda n=step: self.change_columns(n))
            for table, key in (
                (self.hex.table, "M" if step > 0 else "W"),
                (self.editor.table, "M" if step > 0 else "W"),
            ):
                action = QAction(table)
                action.setShortcut(QKeySequence(key))
                action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
                action.triggered.connect(
                    lambda checked=False, n=step: self.change_columns(n)
                )
                table.addAction(action)
        view.addSeparator()
        wave = self.hex.wave_page
        self._action(view, "Zoom in\tCtrl++", lambda: wave.zoom(0.5))
        self._action(view, "Zoom out\tCtrl+-", lambda: wave.zoom(2))
        default = self._action(view, "Default view", self.reset_wave_zoom, "Z")
        default.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        wave.canvas.addAction(default)
        view.aboutToShow.connect(lambda: self.update_view_actions(view))
        self.tabs.currentChanged.connect(lambda _: self.update_view_actions(view))
        selection = self.menuBar().addMenu("&Selection")
        nav = self.menuBar().addMenu("&Find")
        self._action(nav, "Go to file offset…", self.goto, "Ctrl+G")
        self._action(nav, "Align rows at cursor", lambda: self.align_rows(False))
        self._action(nav, "Reset row alignment", lambda: self.align_rows(True))
        self._action(
            nav,
            "Find bytes, number or text…",
            self.find_dialog,
            QKeySequence.StandardKey.Find,
        )
        self._action(nav, "Find next", lambda: self.find(1), "F3")
        self._action(nav, "Find previous", lambda: self.find(-1), "Shift+F3")
        self._action(
            nav, "Next potential map", lambda: self.go_potential(1), "Ctrl+Alt+Down"
        )
        self._action(
            nav, "Previous potential map", lambda: self.go_potential(-1), "Ctrl+Alt+Up"
        )
        self._action(nav, "Find similar maps…", self.find_similar, "Ctrl+Alt+K")
        self._action(nav, "Next changed range", lambda: self.go_change(1), "Alt+Down")
        self._action(
            nav, "Previous changed range", lambda: self.go_change(-1), "Alt+Up"
        )
        maps = self.menuBar().addMenu("&Maps")
        create = self._action(maps, "Create map from selection", self.create_map, "K")
        create.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.hex.addAction(create)
        self.hex.wave_page.addAction(create)
        from .selection_menu import install_selection_menu

        install_selection_menu(self, selection, create)
        self._action(
            maps, "Open map window / dimensions…", self.open_current_map_window
        )
        self._action(maps, "Map properties…", self.edit_map, "Alt+Return")
        self._action(maps, "Extend map edges…", self.extend_map_edges)
        self._action(maps, "Remove map definition", self.remove_map)
        self._action(maps, "Show map in hexdump", self.show_address)
        self._action(maps, "Copy changes to other maps…", self.copy_to_maps)
        maps.addSeparator()
        scan = self._action(maps, "Browse potential maps", self.scan)
        waveform = self._action(maps, "Select a map on binary 2D", self.show_waveform)
        self._action(maps, "Find maps in address range…", self.scan_region)
        self._action(
            maps, "Recognize maps from reference project…", self.reference_maps
        )
        defs = self._action(
            maps, "Import definitions…", self.import_defs, "Ctrl+Shift+I"
        )
        self._action(maps, "Export map pack…", self.export_defs)
        self._action(maps, "Local map database…", self.map_database)
        changes = self.menuBar().addMenu("&Changes")
        self._action(
            changes,
            "Import changed maps from another project…",
            lambda: import_map_changes(self, self.doc, self.maps),
            "Ctrl+Alt+I",
        )
        changes.addSeparator()
        modes = [
            ("Modified binary…", "modified"),
            ("Donor original + modified…", "pair"),
            ("Editor project…", "project"),
            ("WinOLS version…", "ols"),
            ("Editor patch…", "patch"),
            ("Intel HEX…", "ihex"),
            ("Motorola S-record…", "srec"),
            ("IPS patch…", "ips"),
        ]
        for label, mode in modes:
            self._action(
                changes, "Import " + label, lambda m=mode: run_import(self, self.doc, m)
            )
        self._action(
            changes,
            "Import WinOLS text change script…",
            lambda: import_script(self, self.doc),
        )
        changes.addSeparator()
        self._action(
            changes, "Export change patch…", lambda: export_patch(self, self.doc)
        )
        tools = self.menuBar().addMenu("&Tools")
        self._action(tools, "Dyno…", lambda: show_dyno(self))
        help_menu = self.menuBar().addMenu("&Help")
        self._action(
            help_menu, "Workshop guide", lambda: self.guide("workshop.md"), "F1"
        )
        self._action(
            help_menu, "Ćwiczenie po polsku", lambda: self.guide("warsztat-pl.md")
        )
        self._action(
            help_menu,
            "Open teaching files folder",
            lambda: QDesktopServices.openUrl(
                QUrl.fromLocalFile(str(resource_folder("examples")))
            ),
        )
        self._action(
            help_menu, "Supported file formats", lambda: self.guide("formats.md")
        )
        self._action(
            help_menu, "Map tools and recognition", lambda: self.guide("maps.md")
        )
        self._action(
            help_menu, "Importing changes", lambda: self.guide("import-changes.md")
        )
        self._action(help_menu, "Dyno calculations", lambda: self.guide("dyno.md"))
        self._action(
            help_menu,
            "About",
            lambda: QMessageBox.about(
                self,
                "Tuner'sBay",
                f"Tuner'sBay {__version__}\nCommunity calibration editor\nGPL-3.0-or-later",
            ),
        )
        bar = QToolBar("Project", self)
        bar.setMovable(False)
        bar.setObjectName("projectBar")
        self.addToolBar(bar)
        for action, short in [
            (open_action, "Open…"),
            (save_action, "Save project"),
            (scan, "Potential maps"),
            (waveform, "Binary 2D"),
            (defs, "Import definitions…"),
        ]:
            button = bar.addAction(short)
            button.triggered.connect(action.trigger)
        bar.addSeparator()
        self.file_label = QLabel()
        self.file_label.setObjectName("fileLabel")
        bar.addWidget(self.file_label)

    def current_index(self):
        i = self.proxy.mapToSource(self.list.currentIndex())
        return i.row() if i.isValid() else -1

    def _filter_library(self, text):
        self.proxy.setFilterFixedString(text)
        if self.proxy.rowCount() and not self.list.currentIndex().isValid():
            self.list.setCurrentIndex(self.proxy.index(0, 0))
        elif not self.proxy.rowCount() and self.doc:
            self.editor.set_map(None, self.doc.data, self.doc.original)
            self.tabs.setCurrentWidget(self.hex)
            self.tabs.setTabEnabled(0, False)
            self._title()

    def finish_edit(self):
        # A window shortcut can run before Qt commits the focused cell editor.
        for table in (
            self.editor.table,
            self.hex.table,
            *(w.editor.table for w in self.map_windows),
        ):
            if table.state() != QAbstractItemView.State.EditingState:
                continue
            index = table.currentIndex()
            field = table.indexWidget(index)
            if isinstance(field, QLineEdit):
                if not table.model().setData(
                    index, field.text(), Qt.ItemDataRole.EditRole
                ):
                    self.statusBar().showMessage(
                        "Invalid cell value. Correct it or press Escape.", 7000
                    )
                    field.setFocus()
                    return False
                if table.indexWidget(index) is field:
                    table.closeEditor(field, QAbstractItemDelegate.EndEditHint.NoHint)
        return True

    def _select_map(self, index, *_):
        if not index.isValid() or not self.doc:
            return
        i = self.proxy.mapToSource(index).row()
        if 0 <= i < len(self.maps):
            self.editor.set_map(self.maps[i], self.doc.data, self.doc.original)
            self.hex.goto(self.maps[i].offset)
            self.tabs.setTabEnabled(0, True)
            self.tabs.setCurrentWidget(self.editor)
            self._title()

    def _replace_maps(self, maps, preferred=None):
        idx = self.current_index() if preferred is None else preferred
        self.maps = tuple(maps)
        for window in list(self.map_windows):
            if window.registered and window.base not in self.maps:
                window.close()
        self.library_pane.setVisible(bool(self.maps))
        self.library.replace(self.maps)
        self.filter.clear()
        self.library_title.setText(f"Map library   ·   {len(self.maps):,}")
        if self.maps:
            row = max(0, min(idx, len(self.maps) - 1))
            self.list.setCurrentIndex(
                self.proxy.mapFromSource(self.library.index(row, 0))
            )
        else:
            self.tabs.setCurrentWidget(self.hex)
            self.tabs.setTabEnabled(0, False)
            self.editor.set_map(None, self.doc.data, self.doc.original)
        self.hex.overview.set_maps(self.maps)
        self._display_candidates()
        self._title()

    def set_document(self, doc, maps, path=None, *, source_path=None):
        for d in maps:
            d.validate(len(doc.data))
        for window in list(self.map_windows):
            window.close()
        if self.doc:
            self.doc.listeners.remove(self.refresh)
        self.doc, self.path = doc, Path(path) if path else None
        self.search_number += 1
        self.search_key = None
        self.full_scan = None
        self.structural_hits = None
        self.embedded = ()
        self.embedded_message = ""
        self.hits = None
        self.displayed_byte_revision = doc.byte_revision
        self.gallery.set_image(doc.data)
        self.info.setToolTip("")
        self.query, self.last_match = None, -1
        self.hex.set_document(doc)
        self._replace_maps(maps, 0)
        doc.listeners.append(self.refresh)
        self.refresh()
        self.scan(show=not maps)
        original = doc.original
        self.run_task(
            "Locating data areas…",
            lambda: detect_data_areas(original, project_path=source_path),
            lambda areas: self.hex.set_data_areas(
                [(area.start, area.end) for area in areas]
            ),
            check_revision=False,
            on_error=lambda message: self.statusBar().showMessage(
                f"Data Area analysis failed: {message}", 12000
            ),
        )

    def _title(self, *_):
        if not self.doc:
            return
        i = self.current_index()
        in_map = self.tabs.currentWidget() == self.editor and 0 <= i < len(self.maps)
        # The tab already identifies the hexdump. Let the address table use that space.
        is_hex = self.tabs.currentWidget() is self.hex
        self.heading.setVisible(not is_hex)
        self.info.setVisible(not is_hex)
        self.property_btn.setVisible(in_map)
        self.dimensions_btn.setVisible(in_map)
        if in_map:
            d = self.maps[i]
            self.heading.setText(d.name)
            self.info.setText(
                f"0x{d.offset:08X}    ·    {d.rows} rows × {d.cols} columns    ·    {d.dtype} {d.endian}-endian    ·    {d.unit or 'raw units'}"
            )
        elif self.tabs.currentWidget() == self.gallery:
            self.heading.setText("Potential maps")
            start, end = (
                self.search_key[1:] if self.search_key else (0, len(self.doc.data))
            )
            self.info.setText(
                f"{self.doc.name}    ·    0x{start:08X} – 0x{max(start, end - 1):08X}"
                + self.embedded_message
            )
        elif self.tabs.currentWidget() == self.hex.wave_page:
            self.heading.setText("Binary waveform")
            self.info.setText("Select the first and last sample, then create the map.")
        else:
            self.heading.setText("Hexdump")
            self.info.setText(
                "Select cells to define a map. Double-click a value to edit it."
            )
            self.tabs.setTabToolTip(self.tabs.indexOf(self.hex), self.info.text())

    def _status(self, *_):
        if self.doc:
            address = (
                self.hex.wave_page.cursor_offset()
                if self.tabs.currentWidget() == self.hex.wave_page
                else self.hex.selected_offset()
            )
            self.status_text.setText(
                f"0x{address:08X}    ·    {len(self.doc.data):,} bytes    "
            )

    def refresh(self):
        self.hex.refresh()
        if self.doc.byte_revision != self.displayed_byte_revision:
            self.displayed_byte_revision = self.doc.byte_revision
            self.gallery.refresh_image()
            for window in self.map_windows:
                window.editor.refresh()
        if self.maps and self.current_index() >= 0:
            self.editor.refresh()
        self.undo_action.setEnabled(self.doc.can_undo)
        self.redo_action.setEnabled(self.doc.can_redo)
        self.file_label.setText("   " + self.doc.name)
        name = self.path.name if self.path else self.doc.name
        self.setWindowTitle(
            f"{name}{' *' if self.doc.dirty else ''} — Tuner'sBay {__version__}"
        )
        self._status()

    def can_replace(self):
        if not self.finish_edit():
            return False
        if not self.doc or not self.doc.dirty:
            return True
        buttons = QMessageBox.StandardButton
        choice = QMessageBox.question(
            self,
            "Save project?",
            f"Save changes to {self.doc.name}?",
            buttons.Save | buttons.Discard | buttons.Cancel,
            buttons.Save,
        )
        return choice == buttons.Discard or (choice == buttons.Save and self.save())

    def open_workshop(self):
        if self.can_replace():
            self.set_document(*workshop())

    def open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Open an image or project", "", IMAGES
        )
        if path:
            self.open_path(path)

    def open_path(self, path):
        path = Path(path)
        suffix = path.suffix.lower()
        if not self.finish_edit():
            return
        if suffix in {".tbpatch", ".ips"}:
            return run_import(
                self, self.doc, "patch" if suffix == ".tbpatch" else "ips", path
            )
        if suffix == ".winolsskript":
            return import_script(self, self.doc, path)
        if suffix in {
            ".kp",
            ".a2l",
            ".asap2",
            ".dam",
            ".damos",
            ".xdf",
            ".json",
            ".csv",
        }:
            return self.import_defs(path)
        if suffix == ".olsx":
            return self.error(
                "Encrypted OLSX projects require an unencrypted export from their owner."
            )
        if not self.can_replace():
            return
        try:
            if path.suffix.lower() == ".tbproj":
                doc, items = load_project(path)
                self.set_document(doc, [MapDef.from_dict(m) for m in items], path)
            else:
                doc = open_image(self, path)
                if doc is None:
                    return
                if not doc.data:
                    raise ValueError("The image is empty.")
                self.set_document(
                    doc, [], source_path=path if suffix == ".ols" else None
                )
                if path.suffix.lower() == ".ols":
                    self.read_embedded_maps(path)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError) as error:
            self.error(error)

    def save(self, as_new=False):
        if not self.finish_edit():
            return False
        path = self.path
        if not path or as_new:
            dest, _ = QFileDialog.getSaveFileName(
                self,
                "Save editor project",
                str(path or Path(self.doc.name).stem + ".tbproj"),
                PROJECTS,
            )
            if not dest:
                return False
            path = Path(dest)
            if not path.suffix:
                path = path.with_suffix(".tbproj")
        try:
            save_project(path, self.doc, [m.to_dict() for m in self.maps])
        except (OSError, ValueError) as error:
            self.error(error)
            return False
        self.path = path
        self.doc.mark_saved()
        self.refresh()
        self.statusBar().showMessage(f"Saved {path.name}", 5000)
        return True

    def export_bin(self):
        if not self.finish_edit():
            return
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export edited binary",
            Path(self.doc.name).stem + "-edited.bin",
            "Binary (*.bin);;All files (*)",
        )
        if path:
            try:
                export_binary(path, self.doc)
                self.statusBar().showMessage(f"Exported {Path(path).name}", 5000)
            except OSError as error:
                self.error(error)

    def record_maps(self, maps, label, focus):
        old_index = self.current_index()
        before, after = self.maps, tuple(maps)

        def restore(snapshot):
            self._replace_maps(snapshot, focus if snapshot is after else old_index)

        self.doc.apply_metadata(before, after, restore, label)

    def create_map(self):
        if not self.doc.data:
            return
        if self.tabs.currentWidget() == self.hex.wave_page:
            definition = self.hex.waveform_definition()
            if definition is not None:
                if definition in self.maps:
                    self.open_library_map(definition)
                else:
                    self.lookup_saved_properties(
                        definition,
                        lambda resolved: self.record_maps(
                            (*self.maps, resolved),
                            "Create map from waveform",
                            len(self.maps),
                        ),
                    )
            else:
                self.statusBar().showMessage(
                    self.hex.wave_page.summary.text()
                    or "Select a start and an end sample on the waveform.",
                    6000,
                )
            return
        if self.tabs.currentWidget() == self.gallery:
            self.show_waveform()
            return
        offset, rows, cols, stride = self.hex.selection_geometry()
        width = self.hex.model.width
        if len(self.doc.data) - offset < width:
            width, rows, cols, stride = 1, 1, 1, 0
        definition = MapDef(
            f"Map 0x{offset:X}",
            offset,
            rows,
            cols,
            f"u{8 * width}",
            self.hex.model.endian,
            row_stride=stride,
        )

        def edit_properties(resolved):
            dialog = MapPropertiesDialog(resolved, self.doc.data, self)
            if dialog.exec():
                self.record_maps(
                    (*self.maps, dialog.definition), "Create map", len(self.maps)
                )

        self.lookup_saved_properties(definition, edit_properties)

    def enable_cell_actions(self, actions):
        editable = (
            self.tabs.currentWidget() is self.editor
            and self.editor.model.definition is not None
        )
        for action in actions:
            action.setEnabled(editable)

    def update_view_actions(self, menu):
        tab = self.tabs.currentWidget()
        for action in menu.actions():
            action.setEnabled(
                tab in (self.editor, self.hex, self.hex.wave_page)
                if "columns" in action.text()
                else tab is self.hex.wave_page
            )

    def reset_wave_zoom(self):
        wave = self.hex.wave_page
        center = wave.start + wave.count // 2
        count = min(wave.total(), DEFAULT_VISIBLE_SAMPLES)
        wave.set_window(center - count // 2, count)

    def change_columns(self, step):
        tab = self.tabs.currentWidget()
        if tab is self.hex.wave_page:
            tab.nudge_columns(step)
        elif tab is self.hex:
            self.hex.col_count.stepBy(step)
        elif tab is self.editor:
            window = self.open_current_map_window()
            if window:
                window.dimensions.nudge(step, 0)

    def open_current_map_window(self):
        selected = self.selected_definition()
        if selected:
            return self.open_map_window(selected)

    def open_map_window(self, definition):
        if not self.finish_edit():
            return None
        for window in self.map_windows:
            if window.base == definition:
                break
        else:
            window = MapWindow(self, definition, definition in self.maps)
            self.map_windows.append(window)
            window.finished.connect(
                lambda _, dialog=window: self.map_windows.remove(dialog)
            )
            window.applyRequested.connect(
                lambda dialog=window: self.apply_map_window(dialog)
            )
        window.show()
        window.raise_()
        window.activateWindow()
        window.setFocus()
        return window

    def apply_map_window(self, window):
        if (
            not window.dimensions.valid
            or not self.finish_edit()
            or window.document is not self.doc
        ):
            return
        definition = window.dimensions.definition
        maps = list(self.maps)
        index = maps.index(window.base) if window.registered else len(maps)
        if not window.registered and definition in maps:
            index = maps.index(definition)
        maps[index : index + 1] = [definition]
        previous = self.tabs.currentWidget()
        adding = not window.registered
        window.base, window.registered = definition, True
        if tuple(maps) != self.maps:
            self.record_maps(
                maps, "Add map" if adding else "Edit map definition", index
            )
            self.tabs.setCurrentWidget(previous)
        window.dimensions.set_initial(definition)
        window.update_controls()

    def marker_menu(self, definition, point):
        menu = QMenu(self)
        menu.addAction("Open map window", lambda: self.open_map_window(definition))
        menu.addAction(
            "Copy address",
            lambda: QApplication.clipboard().setText(f"0x{definition.offset:X}"),
        )
        menu.addAction(
            "Copy map properties",
            lambda: QApplication.clipboard().setText(
                json.dumps(definition.to_dict(), indent=2, ensure_ascii=False)
            ),
        )
        menu.addAction("Find similar maps…", lambda: self.find_similar(definition))
        nav = menu.addMenu("Navigation")

        def differences():
            window = self.open_map_window(definition)
            if window:
                window.show_differences()

        nav.addAction("Show differences in hexdump", differences)
        nav.addSeparator()
        for direction in ("first", "previous", "next", "last"):

            def jump(checked=False, target=direction):
                window = self.open_map_window(definition)
                if window:
                    window.navigate(target)

            nav.addAction(f"{direction.capitalize()} changed cell", jump)

        def properties():
            window = self.open_map_window(definition)
            if window:
                window.properties()

        menu.addAction("Properties…", properties)
        menu.exec(point)

    def edit_map(self):
        i = self.current_index()
        if i < 0:
            return
        dialog = MapPropertiesDialog(self.maps[i], self.doc.data, self)
        if dialog.exec():
            maps = list(self.maps)
            maps[i] = dialog.definition
            self.record_maps(maps, "Edit map properties", i)

    def remove_map(self):
        i = self.current_index()
        if i >= 0:
            self.record_maps(
                self.maps[:i] + self.maps[i + 1 :], "Remove map definition", i
            )

    def extend_map_edges(self):
        if not self.finish_edit():
            return
        i = self.current_index()
        selected = (
            self.gallery.current_definition()
            if self.tabs.currentWidget() == self.gallery
            else None
        )
        if selected is None and i >= 0:
            selected = self.maps[i]
        if selected is None:
            self.statusBar().showMessage(
                "Select a saved map or a potential map to extend.", 6000
            )
            return
        dialog = ExtentDialog(self, selected, self.doc.data)
        if dialog.exec():
            maps = list(self.maps)
            i = maps.index(selected) if selected in maps else len(maps)
            maps[i : i + 1] = [dialog.definition]
            self.record_maps(maps, "Extend map edges", i)

    def map_database(self):
        if not self.finish_edit():
            return
        i = self.current_index()
        current = (
            self.gallery.current_definition()
            if self.tabs.currentWidget() == self.gallery
            else None
        )
        if current is None and i >= 0:
            current = self.maps[i]
        try:
            dialog = MapDatabaseDialog(
                self,
                database_path(),
                self.doc.original,
                self.doc.name,
                self.maps,
                current,
            )
        except DATABASE_ERRORS as error:
            self.error(error)
            return
        dialog.libraryChanged.connect(self.refresh_database_labels)
        if dialog.exec() and dialog.result_definition is not None:
            definition = dialog.result_definition
            maps = list(self.maps)
            i = next(
                (
                    i
                    for i, d in enumerate(maps)
                    if (d.offset, d.rows, d.cols)
                    == (definition.offset, definition.rows, definition.cols)
                ),
                len(maps),
            )
            if i < len(maps) and maps[i] == definition:
                self.open_library_map(maps[i])
            else:
                maps[i : i + 1] = [definition]
                self.record_maps(maps, "Use map database definition", i)

    def lookup_saved_properties(self, definition, callback):
        library = database_path()
        if not library.exists():
            callback(definition)
            return
        original = self.doc.original
        hit = Candidate(definition, None, "Manual selection")

        def finish(resolved, error=None):
            if database_path() != library:
                self.lookup_saved_properties(definition, callback)
                return
            if error:
                self.statusBar().showMessage(f"Local map database: {error}", 10000)
            callback(resolved)

        self.run_task(
            "Checking saved map properties…",
            lambda: recognize_saved([hit], original, library)[0].definition,
            finish,
            on_error=lambda error: finish(definition, error),
        )

    def show_address(self):
        i = self.current_index()
        if i >= 0:
            self.tabs.setCurrentWidget(self.hex)
            self.hex.goto(self.maps[i].offset)

    def show_waveform(self, definition=None):
        self.tabs.setCurrentWidget(self.hex.wave_page)
        self.hex.wave_page.canvas.setFocus()
        if definition is not None:
            self.hex.show_waveform_range(definition)
        self._status()

    def open_library_map(self, definition):
        if definition in self.maps:
            self.filter.clear()
            index = self.library.index(self.maps.index(definition), 0)
            self.list.setCurrentIndex(self.proxy.mapFromSource(index))
            self.tabs.setCurrentWidget(self.editor)

    def copy_to_maps(self):
        i = self.current_index()
        if i >= 0:
            copy_map_changes(self, self.doc, self.maps[i], self.maps)

    def go_change(self, direction):
        address = self.hex.overview.next_change(self.hex.selected_offset(), direction)
        if address is None:
            self.statusBar().showMessage("No edited bytes in this image", 5000)
            return
        self.tabs.setCurrentWidget(self.hex)
        if address % self.hex.model.width:
            self.hex.bits.setCurrentIndex(0)
        self.hex.goto(address)

    def potential_definitions(self):
        if self.search_key is None:
            return []
        _, start, end = self.search_key
        tables = {}
        for hits in (self.embedded, self.hits or ()):
            for hit in hits:
                d = hit.definition
                if start <= d.offset and d.end <= end:
                    tables.setdefault((d.offset, d.rows, d.cols), d)
        return list(tables.values())

    def go_potential(self, direction):
        candidates = self.potential_definitions()
        if not candidates:
            self.statusBar().showMessage(
                "No potential maps available in the current search range", 5000
            )
            return
        by_offset = {}
        for d in candidates:
            by_offset.setdefault(d.offset, d)
        offsets = sorted(by_offset)
        wave = self.hex.wave_page
        current = self.hex.selected_offset()
        if self.tabs.currentWidget() == wave:
            current = (
                wave.template.offset
                if wave.template and wave._template_matches()
                else wave.cursor_offset()
            )
        elif (
            self.tabs.currentWidget() == self.gallery
            and self.gallery.current_definition()
        ):
            current = self.gallery.current_definition().offset
        i = (
            bisect_right(offsets, current)
            if direction > 0
            else bisect_left(offsets, current) - 1
        )
        d = by_offset[offsets[i % len(offsets)]]
        if self.tabs.currentWidget() == wave:
            self.show_waveform(d)
        else:
            self.tabs.setCurrentWidget(self.hex)
            self.hex.goto(d.offset)
        self.statusBar().showMessage(
            f"{d.name}   ·   0x{d.offset:X}–0x{d.end - 1:X}   ·   {d.rows} × {d.cols}",
            5000,
        )

    def selected_definition(self):
        tab = self.tabs.currentWidget()
        if tab == self.gallery:
            source = self.gallery.current_definition()
        elif tab == self.hex.wave_page:
            source = self.hex.wave_page.definition()
        elif tab == self.hex:
            pos = self.hex.selected_offset()
            source = next(self.hex.wave_page.candidates_in(pos, pos + 1), None)
        else:
            idx = self.current_index()
            source = self.maps[idx] if idx >= 0 else None
        return source

    def find_similar(self, source=None):
        source = source or self.selected_definition()
        if source is None:
            self.statusBar().showMessage(
                "Select a project map, a potential map or a range in Binary 2D first",
                8000,
            )
            return
        tolerance = QDoubleSpinBox()
        tolerance.setRange(0, 100)
        tolerance.setDecimals(2)
        tolerance.setSuffix(" %")
        tolerance.setValue(5)
        project, potential, axes = (
            QCheckBox("Project maps"),
            QCheckBox("Potential maps"),
            QCheckBox("Require identical axis addresses"),
        )
        project.setChecked(True)
        potential.setChecked(True)
        if not form_dialog(
            self,
            "Find similar maps",
            [
                ("Reference", QLabel(source.name)),
                ("Maximum cell difference (% of raw value span)", tolerance),
                ("Search in", project),
                ("", potential),
                ("", axes),
            ],
        ):
            return
        targets = list(self.maps) if project.isChecked() else []
        if potential.isChecked():
            registered = {(d.offset, d.rows, d.cols) for d in targets}
            targets.extend(
                d
                for d in self.potential_definitions()
                if (d.offset, d.rows, d.cols) not in registered
            )
        image, limit, exact_axes = (
            self.doc.original,
            tolerance.value(),
            axes.isChecked(),
        )
        self.run_task(
            "Comparing original map cells…",
            lambda: similar_maps(source, targets, image, limit, match_axes=exact_axes),
            self.review_similar,
        )

    def review_similar(self, matches):
        if not matches:
            self.statusBar().showMessage(
                "No maps match the selected shape and tolerance", 8000
            )
            return
        maps = [d for d, _ in matches]
        picker = MapPicker(
            "Similar maps",
            maps,
            self.doc.original,
            details=[
                f"Maximum raw cell difference: {difference:.4g}% of reference span"
                for _, difference in matches
            ],
            parent=self,
        )
        buttons = picker.findChild(QDialogButtonBox)
        locate = buttons.addButton(
            "Show in binary 2D", QDialogButtonBox.ButtonRole.ActionRole
        )

        def locate_current():
            row = picker.table.currentIndex().row()
            if row >= 0:
                d = maps[picker.model.indices[row]]
                picker.reject()
                self.show_waveform(d)

        locate.clicked.connect(locate_current)
        picker.table.doubleClicked.connect(lambda _: locate_current())
        if picker.exec():
            self._add_maps(picker.selection(), "Add similar maps")

    def goto(self):
        val, ok = QInputDialog.getText(
            self,
            "Go to file offset",
            "Hexadecimal offset",
            text=f"{self.hex.selected_offset():X}",
        )
        if ok:
            try:
                address = int(val, 16)
                if not 0 <= address < len(self.doc.data):
                    raise ValueError("Offset outside image")
                self.tabs.setCurrentWidget(self.hex)
                self.hex.goto(address)
            except ValueError as error:
                self.error(error)

    def align_rows(self, reset):
        self.tabs.setCurrentWidget(self.hex)
        self.hex.align_rows(reset)

    def find_dialog(self):
        mode = QComboBox()
        mode.addItems(["Hex bytes", "Decimal value", "Text (UTF-8)"])
        entry = QLineEdit()
        if not form_dialog(
            self, "Search image", [("Interpret as", mode), ("Find", entry)]
        ):
            return
        try:
            if mode.currentIndex() == 0:
                needle = bytes.fromhex(entry.text().replace("0x", "").replace("0X", ""))
            elif mode.currentIndex() == 1:
                needle = int(entry.text()).to_bytes(
                    self.hex.model.width, self.hex.model.endian
                )
            else:
                needle = entry.text().encode()
            if not needle:
                raise ValueError("Enter a value to find")
        except (ValueError, OverflowError) as error:
            self.error(error)
            return
        self.query, self.last_match = needle, -1
        self.find(1)

    def find(self, direction):
        if not self.query:
            self.find_dialog()
            return
        data = self.doc.data
        start = (
            self.hex.selected_offset()
            if self.last_match < 0
            else self.last_match + direction
        )
        if direction == 1:
            pos = data.find(self.query, max(0, start))
            if pos < 0:
                pos = data.find(self.query)
        else:
            pos = data.rfind(self.query, 0, max(0, start + len(self.query)))
            if pos < 0:
                pos = data.rfind(self.query)
        if pos < 0:
            self.statusBar().showMessage("No match in this image", 8000)
            return
        self.last_match = pos
        self.tabs.setCurrentWidget(self.hex)
        self.hex.goto(pos)
        self.statusBar().showMessage(f"Match at 0x{pos:X}", 5000)

    def run_task(
        self, title, operation, callback, *, check_revision=True, on_error=None
    ):
        self.job_number += 1
        task = Task(self.job_number, operation)
        revision = self.doc.revision if check_revision else None
        self.jobs[self.job_number] = (task, self.doc, revision, callback, on_error)
        task.signals.finished.connect(self._task_finished)
        self.statusBar().showMessage(title)
        self.worker_pool.start(task)

    @Slot(int, object, str)
    def _task_finished(self, number, result, err):
        job = self.jobs.pop(number, None)
        if job is None:
            return
        _, doc, revision, callback, on_error = job
        if self.doc is not doc:
            return
        self.statusBar().clearMessage()
        if err:
            (on_error or self.error)(err)
        elif revision is not None and doc.revision != revision:
            self.statusBar().showMessage(
                "Image changed during analysis. Run the search or import again.", 9000
            )
        else:
            callback(result)

    def scan(self, layout="auto", start=0, end=None, *, show=True):
        image = self.doc.original
        end = len(image) if end is None else end
        key = (layout, start, end)
        if show:
            self.tabs.setCurrentWidget(self.gallery)
        if self.search_key == key and not self.search_failed:
            return
        self.search_number += 1
        request = self.search_number
        self.search_key = key
        self.search_failed = False
        self._title()
        whole_image = key == ("auto", 0, len(image))
        if whole_image and self.full_scan is not None:
            self.structural_hits = self.full_scan
            self.refresh_database_labels()
            return
        self.structural_hits = None
        self.hits = None
        self.hex.set_candidates(self.maps)
        self.tabs.setTabText(self.gallery_tab, "Potential maps…")
        self.gallery.set_scanning()

        def finish(hits):
            if whole_image:
                self.full_scan = hits
            if request == self.search_number:
                self.structural_hits = hits
                self.refresh_database_labels()

        def failed(message):
            if request == self.search_number:
                self.search_failed = True
                if self.embedded:
                    self.hits = ()
                    self._display_candidates()
                    self.statusBar().showMessage(
                        f"Structural search failed: {message}", 12000
                    )
                else:
                    self.gallery.set_error(message)
                    self.tabs.setTabText(self.gallery_tab, "Potential maps")

        self.run_task(
            "Looking for potential maps…",
            lambda: detect_maps(image, start, end, layout=layout),
            finish,
            check_revision=False,
            on_error=failed,
        )

    def refresh_database_labels(self):
        self.library_generation += 1
        generation = self.library_generation
        request = self.search_number
        raw = self.structural_hits
        if raw is None:
            return  # The running detector will read the current database when it finishes.
        original = self.doc.original
        library = database_path()

        def finish(hits, error=None):
            if request != self.search_number or generation != self.library_generation:
                return
            self.hits = hits
            self._display_candidates()
            if error:
                self.statusBar().showMessage(f"Local map database: {error}", 10000)

        if raw and library.exists():
            self.run_task(
                "Checking saved map properties…",
                lambda: recognize_saved(raw, original, library),
                finish,
                check_revision=False,
                on_error=lambda error: finish(raw, error),
            )
        else:
            finish(raw)

    def _display_candidates(self):
        self.gallery.set_existing(self.maps)
        if self.search_key is None or (self.hits is None and not self.embedded):
            self.hex.set_candidates(self.maps)
            return
        _, start, end = self.search_key

        def geometry(d):
            return d.offset, d.rows, d.cols

        entries = {}
        for candidate in self.embedded:
            definition = candidate.definition
            if start <= definition.offset and definition.end <= end:
                entries.setdefault(geometry(definition), candidate)
        for candidate in self.hits or ():
            entries.setdefault(geometry(candidate.definition), candidate)
        for definition in self.maps:
            if start <= definition.offset and definition.end <= end:
                entries.setdefault(
                    geometry(definition),
                    Candidate(definition, 0.0, "Project map definition"),
                )
        self.gallery.set_candidates(list(entries.values()))
        # A saved definition supplies the known encoding and axes for the same table.
        overlays = {shape: item.definition for shape, item in entries.items()}
        overlays.update((geometry(d), d) for d in self.maps)
        self.hex.set_candidates(list(overlays.values()))
        self.tabs.setTabText(self.gallery_tab, f"Potential maps ({len(entries):,})")
        self._title()

    def read_embedded_maps(self, path):
        image, base = self.doc.original, self.doc.base_address

        def loaded(result):
            definitions = sorted(result.maps, key=lambda d: d.rows == d.cols == 1)
            self.embedded = [
                Candidate(
                    d,
                    None,
                    "Embedded OLS definition. Unspecified storage uses unsigned little-endian values.",
                )
                for d in definitions
            ]
            self.embedded_message = (
                f"    ·    {len(definitions):,} embedded definitions"
            )
            self.info.setToolTip("\n".join(result.warnings[:20]))
            self._display_candidates()
            self._title()

        def failed(message):
            self.embedded_message = "    ·    Embedded definitions could not be read"
            self.info.setToolTip(str(message))
            self._title()

        self.run_task(
            "Reading embedded map definitions…",
            lambda: load_definitions(path, image, base),
            loaded,
            check_revision=False,
            on_error=failed,
        )

    def add_candidates(self):
        if self.finish_edit():
            self._add_maps(self.gallery.selected_definitions(), "Add potential maps")

    def _add_maps(self, definitions, label):
        saved = {(m.offset, m.rows, m.cols): m for m in self.maps}
        additions = []
        for d in definitions:
            shape = (d.offset, d.rows, d.cols)
            if shape not in saved:
                additions.append(d)
                saved[shape] = d
        if additions:
            self.record_maps((*self.maps, *additions), label, len(self.maps))
        elif definitions:
            d = definitions[0]
            self.open_library_map(saved[d.offset, d.rows, d.cols])

    def scan_region(self):
        offset, rows, cols, stride = self.hex.selection_geometry()
        width = self.hex.model.width
        span = (rows - 1) * (stride or cols * width) + cols * width
        bounds = (
            self.hex.waveform_bounds()
            if self.tabs.currentWidget() == self.hex.wave_page
            else None
        )
        if bounds:
            offset, stop = bounds
        else:
            stop = (
                min(offset + span, len(self.doc.data))
                if span > width
                else len(self.doc.data)
            )
        first = QLineEdit(f"0x{offset:X}")
        last = QLineEdit(f"0x{stop - 1:X}")
        layout = QComboBox()
        layout.addItem("Automatic", "auto")
        layout.addItem("General structural search", "generic")
        layout.addItem("Bosch counted axes", "bosch")
        if not form_dialog(
            self,
            "Search for maps in a file range",
            [
                ("Layout", layout),
                ("First byte (hex)", first),
                ("Last byte, inclusive (hex)", last),
            ],
        ):
            return
        try:
            start, end = int(first.text(), 16), int(last.text(), 16) + 1
            if not 0 <= start < end <= len(self.doc.data):
                raise ValueError("Choose a nonempty address range inside the image.")
        except ValueError as error:
            self.error(error)
            return
        self.scan(layout.currentData(), start, end)

    def reference_maps(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select a reference project", "", PROJECTS
        )
        if path:
            original = self.doc.original
            self.run_task(
                "Matching reference tables and axes…",
                lambda: recognize_reference_maps(path, original),
                lambda result: self.pick(
                    "Maps located by reference data",
                    result.maps,
                    warnings=result.warnings,
                ),
            )

    def import_defs(self, path=None):
        if path is None:
            path, _ = QFileDialog.getOpenFileNames(
                self, "Import map definitions", "", DEFINITIONS
            )
        if not path:
            return
        base = QLineEdit(f"0x{self.doc.base_address:X}")
        dtype = QComboBox()
        dtype.addItems(["u16", "i16", "u8", "i8", "u32", "i32", "f32", "f64"])
        order = QComboBox()
        order.addItems(["little", "big"])
        if not form_dialog(
            self,
            "Definition addressing",
            [
                ("ECU address at file offset 0", base),
                ("Type if absent from file", dtype),
                ("Byte order if absent", order),
            ],
        ):
            return
        try:
            address = int(base.text(), 0)
            if address < 0:
                raise ValueError("Base address must be nonnegative")
        except ValueError as error:
            self.error(error)
            return
        data = bytes(self.doc.data)
        original = self.doc.original
        typ, endian = dtype.currentText(), order.currentText()
        self.run_task(
            "Reading definitions…",
            lambda: load_definition_files(
                path,
                data,
                address,
                default_dtype=typ,
                default_endian=endian,
                original_image=original,
            ),
            lambda result: self.pick(
                "Import definitions", result.maps, warnings=result.warnings
            ),
        )

    def pick(self, title, maps, **kwargs):
        if not maps:
            notes = kwargs.get("warnings") or []
            QMessageBox.information(
                self,
                title,
                "No maps found." + ("\n" + "\n".join(notes[:12]) if notes else ""),
            )
            return
        picker = MapPicker(title, maps, self.doc.data, parent=self, **kwargs)
        if picker.exec():
            present = set(self.maps)
            additions = []
            for definition in picker.selection():
                if definition not in present:
                    additions.append(definition)
                    present.add(definition)
            if additions:
                self.record_maps((*self.maps, *additions), title, len(self.maps))
            self.statusBar().showMessage(
                f"Added {len(additions)} map definitions", 6000
            )

    def export_defs(self):
        path, _ = QFileDialog.getSaveFileName(
            self,
            "Export map definitions",
            Path(self.doc.name).stem + "-maps.json",
            "Map pack (*.json)",
        )
        if path:
            try:
                save_definitions(path, self.maps)
                self.statusBar().showMessage(
                    f"Exported {len(self.maps)} definitions", 5000
                )
            except (OSError, ValueError) as error:
                self.error(error)

    def guide(self, name):
        path = resource_folder("docs") / name
        try:
            body = path.read_text(encoding="utf-8")
        except OSError as error:
            self.error(error)
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Tuner'sBay · Help")
        dlg.resize(800, 650)
        layout = QVBoxLayout(dlg)
        reader = QTextBrowser()
        reader.setOpenExternalLinks(True)
        reader.document().setBaseUrl(QUrl.fromLocalFile(str(path.resolve())))
        reader.setMarkdown(body)
        layout.addWidget(reader)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dlg.reject)
        layout.addWidget(close)
        dlg.exec()

    def error(self, error):
        QMessageBox.warning(self, "Tuner'sBay", str(error))

    def dragEnterEvent(self, event):
        urls = event.mimeData().urls()
        if (
            urls
            and all(u.isLocalFile() for u in urls)
            and (
                len(urls) == 1
                or all(Path(u.toLocalFile()).suffix.lower() == ".csv" for u in urls)
            )
        ):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls()]
        if len(paths) == 1:
            self.open_path(paths[0])
        elif (
            paths
            and all(p.suffix.lower() == ".csv" for p in paths)
            and self.finish_edit()
        ):
            self.import_defs(paths)
        else:
            return
        event.acceptProposedAction()

    def closeEvent(self, event):
        if self.can_replace():
            for window in list(self.map_windows):
                window.close()
            self.finish_jobs()
            event.accept()
        else:
            event.ignore()

    def finish_jobs(self):
        self.worker_pool.clear()
        self.worker_pool.waitForDone()
        self.jobs.clear()
