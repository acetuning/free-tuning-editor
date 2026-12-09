"""Native selection commands for rectangular tables and the binary sample view."""

from weakref import ref

from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt
from PySide6.QtGui import QKeySequence

from .hex_table import HexTable

COMMANDS = (
    ("cell", "Select cell"),
    ("row", "Select row"),
    ("column", "Select column"),
    ("all", "Select all"),
    ("screen", "Select screen"),
    ("clear", "Select nothing"),
)


def visible_cells(table):
    model = table.model()
    top, left = max(0, table.rowAt(0)), max(0, table.columnAt(0))
    bottom = table.rowAt(max(0, table.viewport().height() - 1))
    right = table.columnAt(max(0, table.viewport().width() - 1))
    if bottom < 0:
        bottom = model.rowCount() - 1
    if right < 0:
        right = model.columnCount() - 1
    first = model.first_row if isinstance(table, HexTable) else 0
    return first + top, left, first + bottom, right


def current_cell(table):
    model = table.model()
    if isinstance(table, HexTable):
        return divmod(
            (table.current_offset() - model.first) // model.width, model.columns
        )
    index = table.currentIndex()
    return (
        (index.row(), index.column()) if index.isValid() else visible_cells(table)[:2]
    )


def select_rectangle(table, bounds):
    if isinstance(table, HexTable):
        table.set_file_selection(bounds)
    elif bounds is None:
        table.clearSelection()
    else:
        top, left, bottom, right = bounds
        model = table.model()
        selection = QItemSelection(model.index(top, left), model.index(bottom, right))
        table.selectionModel().select(
            selection, QItemSelectionModel.SelectionFlag.ClearAndSelect
        )


def select_table(table, command):
    model = table.model()
    if model is None or not model.rowCount() or not model.columnCount():
        return
    if command == "clear":
        select_rectangle(table, None)
        return
    row, col = current_cell(table)
    top, left, bottom, right = visible_cells(table)
    last_row = (
        model.file_rows() - 1 if isinstance(table, HexTable) else model.rowCount() - 1
    )
    last_col = model.columnCount() - 1
    bounds = {
        "cell": (row, col, row, col),
        "row": (row, 0, row, last_col),
        "column": (top, col, bottom, col),
        "all": (0, 0, last_row, last_col),
        "screen": (top, left, bottom, right),
    }
    select_rectangle(table, bounds[command])


def populate_table_selection(menu, table):
    """Populate an existing map table's context submenu."""
    for command, label in COMMANDS:
        action = menu.addAction(label)
        action.triggered.connect(
            lambda _checked=False, cmd=command: select_table(table, cmd)
        )
        action.setEnabled(bool(table.model() and table.model().rowCount()))


def select_samples(wave, first, last):
    wave.template = None
    wave.anchor, wave.cursor = first, last
    wave.pending = False
    wave.update_selection(final=True)


def wave_cursor(wave):
    if wave.navigation_sample is not None:
        return wave.navigation_sample
    return wave.cursor if wave.cursor is not None else wave.start


def select_wave(wave, command):
    if command == "clear":
        wave.clear_selection()
        return
    cursor = wave_cursor(wave)
    if command == "cell":
        first = last = cursor
    elif command == "all":
        first, last = 0, wave.total() - 1
    elif command == "screen":
        first, last = wave.start, wave.start + wave.count - 1
    elif command == "row":
        columns = wave.manual_columns.value()
        if columns:
            origin = (
                wave.anchor + (wave.cursor < wave.anchor)
                if wave.anchor is not None
                else 0
            )
            first = origin + (cursor - origin) // columns * columns
            first, last = max(0, first), min(wave.total() - 1, first + columns - 1)
        else:
            lane = next(
                ((s, n) for s, n, _ in wave.canvas.lanes() if s <= cursor < s + n), None
            )
            if lane is None:
                wave.reveal(cursor)
                lane = next(
                    (s, n) for s, n, _ in wave.canvas.lanes() if s <= cursor < s + n
                )
            first, count = lane
            last = first + count - 1
    else:
        return
    select_samples(wave, first, last)


def install_selection_menu(workbench, menu, create_action):
    """Add the workbench Selection menu. Beginning/end markers are scoped to one view and geometry."""
    commands = {}
    markers = {}

    def targets():
        page = workbench.tabs.currentWidget()
        if page is workbench.hex:
            return page.table, None
        if page is workbench.editor:
            return page.table, None
        if page is workbench.hex.wave_page:
            return None, page
        return None, None

    def execute(command):
        if not workbench.finish_edit():
            return
        table, wave = targets()
        if table is None and wave is None:
            if workbench.tabs.currentWidget() is workbench.gallery and command in {
                "all",
                "clear",
            }:
                workbench.gallery._check(command == "all")
            return
        if wave is not None and not wave.total():
            return
        if table is not None and not table.model().rowCount():
            return
        target = table if table is not None else wave
        if command in {"begin", "end"}:
            if wave is not None:
                context = (ref(workbench.doc), wave.origin, wave.width_bytes())
                point = wave_cursor(wave)
            elif isinstance(table, HexTable):
                m = table.model()
                context = (ref(workbench.doc), m.width, m.columns, m.first)
                point = current_cell(table)
            else:
                context = (ref(workbench.doc), ref(table.model().definition))
                point = current_cell(table)
            previous_context, endpoints = markers.get(target, (None, {}))
            if previous_context != context:
                endpoints = {}
            endpoints[command] = point
            markers[target] = context, endpoints
            if len(endpoints) == 2:
                a, b = endpoints["begin"], endpoints["end"]
                if wave is not None:
                    select_samples(wave, a, b)
                else:
                    select_rectangle(
                        table,
                        (
                            min(a[0], b[0]),
                            min(a[1], b[1]),
                            max(a[0], b[0]),
                            max(a[1], b[1]),
                        ),
                    )
            else:
                workbench.statusBar().showMessage(
                    "Selection beginning marked."
                    if command == "begin"
                    else "Selection end marked.",
                    4500,
                )
            return
        if command == "clear":
            markers.pop(target, None)
        if table is not None:
            select_table(table, command)
        else:
            select_wave(wave, command)

    for command, label in COMMANDS:
        action = menu.addAction(label)
        action.triggered.connect(lambda _checked=False, cmd=command: execute(cmd))
        commands[command] = action
    for cmd, shortcut in (
        ("cell", "Ins"),
        ("all", QKeySequence.StandardKey.SelectAll),
        ("clear", "Del"),
    ):
        action = commands[cmd]
        action.setShortcut(QKeySequence(shortcut))
        action.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)
        for widget in (
            workbench.hex.table,
            workbench.editor.table,
            workbench.hex.wave_page.canvas,
        ):
            widget.addAction(action)
    menu.addSeparator()
    for command, label, key in (
        ("begin", "Selection beginning", "Ctrl+Shift+B"),
        ("end", "Selection end", "Ctrl+Shift+K"),
    ):
        action = menu.addAction(label)
        action.setShortcut(QKeySequence(key))
        action.triggered.connect(lambda _checked=False, cmd=command: execute(cmd))
        commands[command] = action
    menu.addSeparator()
    # The existing QAction owns the K shortcut in Hexdump and Binary 2D.
    create = menu.addAction("Selection → Map\t" + create_action.shortcut().toString())
    create.triggered.connect(create_action.trigger)

    def update():
        table, wave = targets()
        has_table = (
            table is not None
            and table.model() is not None
            and table.model().rowCount() > 0
        )
        has_wave = wave is not None and wave.total() > 0
        gallery = workbench.tabs.currentWidget() is workbench.gallery
        for cmd, action in commands.items():
            action.setEnabled(
                has_table
                or (has_wave and cmd != "column")
                or (gallery and cmd in {"all", "clear"})
            )
        create.setEnabled(
            (
                workbench.tabs.currentWidget() is workbench.hex
                and bool(workbench.hex.table.global_selection())
            )
            or (has_wave and wave.create.isEnabled())
        )

    menu.aboutToShow.connect(update)
    workbench.tabs.currentChanged.connect(update)
    return commands
