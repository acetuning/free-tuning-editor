import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMenu

from tunersbay.document import Document
from tunersbay.hexview import HexView
from tunersbay.map_ui import MapEditor
from tunersbay.maps import MapDef
from tunersbay.selection_menu import (
    populate_table_selection,
    select_table,
    visible_cells,
)
from tunersbay.workbench import MapPropertiesDialog, Workbench


def actions(menu):
    menu.aboutToShow.emit()
    return {
        action.text().split("\t")[0]: action
        for action in menu.actions()
        if action.text()
    }


def rectangle(table):
    selected = table.selectionModel().selection()
    if not selected:
        return None
    assert len(selected) == 1
    r = selected[0]
    return (r.top(), r.left(), r.bottom(), r.right())


def test_large_hex_selections_are_absolute_and_do_not_expand_the_qt_model():
    _app = QApplication.instance() or QApplication([])
    h = HexView()
    h.resize(680, 480)
    h.set_document(Document(bytes(8 * 1024 * 1024)))
    h.show()
    try:
        table, model = h.table, h.model
        h.bits.setCurrentIndex(0)
        h.col_count.setValue(64)
        h.center_on_address(6 * 1024 * 1024 + 17)
        table.horizontalScrollBar().setValue(340)
        QApplication.processEvents()
        row, col = divmod(h.selected_offset(), 64)
        expected = visible_cells(table)
        assert expected[0] > 10000 and 0 < expected[1] < expected[3] < 63
        select_table(table, "cell")
        assert table.global_selection() == (row, col, row, col)
        select_table(table, "row")
        assert table.global_selection() == (row, 0, row, 63)
        select_table(table, "column")
        assert table.global_selection() == (expected[0], col, expected[2], col)
        select_table(table, "screen")
        assert table.global_selection() == expected
        select_table(table, "all")
        assert table.global_selection() == (0, 0, 131071, 63)
        assert model.rowCount() < 150 and len(table.selectionModel().selection()) == 1
        table.scroll_file(0)
        select_table(table, "clear")
        assert (
            table.global_selection() is None
            and not table.selectionModel().hasSelection()
        )
    finally:
        h.close()
        h.wave_page.close()


def test_popup_table_commands_use_native_rectangles():
    _app = QApplication.instance() or QApplication([])
    editor = MapEditor()
    editor.resize(720, 440)
    editor.set_map(MapDef("Large table", 0, 400, 180, "u8"), bytes(72000))
    editor.show()
    try:
        table = editor.table
        table.setCurrentIndex(table.model().index(203, 87))
        QApplication.processEvents()
        top, left, bottom, right = visible_cells(table)
        menu = QMenu(editor)
        populate_table_selection(menu, table)
        commands = actions(menu)
        for label, rect in (
            ("Select cell", (203, 87, 203, 87)),
            ("Select row", (203, 0, 203, 179)),
            ("Select column", (top, 87, bottom, 87)),
            ("Select all", (0, 0, 399, 179)),
            ("Select screen", (top, left, bottom, right)),
            ("Select nothing", None),
        ):
            commands[label].trigger()
            assert rectangle(table) == rect
    finally:
        editor.close()


@pytest.fixture
def workbench():
    _app = QApplication.instance() or QApplication([])
    w = Workbench()
    w.resize(980, 600)
    w.show()
    QApplication.processEvents()
    yield w
    w.doc.mark_saved()
    w.close()


def test_workbench_marks_can_be_set_in_reverse_order_and_create_real_map(workbench):
    w = workbench
    menu = next(a.menu() for a in w.menuBar().actions() if a.text() == "&Selection")
    h = w.hex
    w.tabs.setCurrentWidget(h)
    h.bits.setCurrentIndex(0)
    h.col_count.setValue(16)
    h.goto(0x35)
    commands = actions(menu)
    commands["Selection end"].trigger()
    h.goto(0x22)
    commands["Selection beginning"].trigger()
    assert h.table.global_selection() == (2, 2, 3, 5)
    before = len(w.maps)
    with patch.object(
        MapPropertiesDialog, "exec", return_value=QDialog.DialogCode.Accepted
    ):
        actions(menu)["Selection → Map"].trigger()
    assert len(w.maps) == before + 1
    added = w.maps[-1]
    assert (added.offset, added.rows, added.cols, added.row_stride) == (0x22, 2, 4, 16)
    w.doc.undo()
    assert len(w.maps) == before


def test_waveform_selection_commands_cover_exact_samples(workbench):
    w = workbench
    menu = next(a.menu() for a in w.menuBar().actions() if a.text() == "&Selection")
    wave = w.hex.wave_page
    w.tabs.setCurrentWidget(wave)
    wave.type_box.setCurrentText("u8")
    wave.set_window(50, 48)
    wave.center_on_address(90)
    wave.manual_columns.setValue(8)
    commands = actions(menu)
    commands["Select cell"].trigger()
    assert wave.bounds() == (90, 91)
    commands["Select row"].trigger()
    assert wave.bounds() == (90, 98)
    commands["Select nothing"].trigger()
    commands["Select screen"].trigger()
    assert wave.bounds() == (wave.start, wave.start + wave.count)
    commands["Select all"].trigger()
    assert wave.bounds() == (0, wave.total())
    commands["Select nothing"].trigger()
    wave.center_on_address(90)
    commands["Selection end"].trigger()
    wave.center_on_address(49)
    commands["Selection beginning"].trigger()
    assert wave.bounds() == (49, 91)
