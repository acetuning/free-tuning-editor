import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tunersbay.document import Document
from tunersbay.hexview import HexView
from tunersbay.maps import MapDef


@pytest.fixture
def hex_window():
    app = QApplication.instance() or QApplication([])
    view = HexView()
    doc = Document(bytes(range(256)) * 8192)
    view.set_document(doc)
    view.model.writeRequested.connect(
        lambda offset, data: doc.write(offset, data, "edit")
    )
    view.resize(1050, 750)
    view.show()
    app.processEvents()
    yield view
    view.close()


def test_large_file_scroll_edit_last_byte_and_home(hex_window):
    h = hex_window
    m = h.model
    h.goto(len(m.doc.data) - 1)
    assert h.selected_offset() == len(m.doc.data) - 1
    assert m.rowCount() < 200 and m.file_rows() > 100000
    assert m.offset(h.table.currentIndex()) == len(m.doc.data) - 1
    assert m.setData(h.table.currentIndex(), "19", Qt.ItemDataRole.EditRole)
    assert m.doc.data[-1] == 0x19
    assert m.doc.undo() and m.doc.data[-1] == 255
    QTest.keyClick(h.table, Qt.Key.Key_Home, Qt.KeyboardModifier.ControlModifier)
    assert h.selected_offset() == h.table.file_scroll.value() == 0
    assert m.first_row == 0


def test_scroll_window_global_selection_and_column_header(hex_window):
    h = hex_window
    table = h.table
    table.choose(4, 2)
    table.choose(11003, 3, extend=True)
    assert h.selection_geometry() == ((4 * 12 + 2) * 2, 11000, 2, 24)
    table.file_scroll.setValue(3845)
    assert h.selection_geometry() == ((4 * 12 + 2) * 2, 11000, 2, 24)
    assert table.rowAt(0) + h.model.first_row == 3845
    header = table.horizontalHeader()
    QTest.mouseClick(
        header.viewport(),
        Qt.MouseButton.LeftButton,
        pos=QPoint(header.sectionViewportPosition(5) + 6, 8),
    )
    assert table.global_selection() == (0, 5, h.model.file_rows() - 1, 5)
    table.selectAll()
    assert h.selection_geometry()[:3] == (0, h.model.file_rows(), h.model.columns)


def test_signal_matches_scrolled_file_positions(hex_window):
    h = hex_window
    row = 31795
    offset = row * 24 + 7
    h.set_candidates([MapDef("Odd start", offset, 1, 19, "u8")])
    h.table.file_scroll.setValue(row)
    QApplication.processEvents()
    h.wave.grab()
    assert h.wave.start == row * 24
    assert "Odd start" in h.wave.candidate_tip(offset - 1)
    h.table.file_scroll.setValue(row + 1500)
    QApplication.processEvents()
    h.wave.grab()
    assert h.wave.start == (row + 1500) * 24
    assert h.wave.candidate_tip(h.wave.start) == ""


def test_extended_keyboard_selection_and_deferred_scroll(hex_window):
    h = hex_window
    table = h.table
    table.choose(1803, 5)
    for _ in range(10):
        QTest.keyClick(table, Qt.Key.Key_PageDown, Qt.KeyboardModifier.ShiftModifier)
    rows = h.selection_geometry()[1]
    assert (
        rows > h.model.rowCount() and h.selection_geometry()[0] == (1803 * 12 + 5) * 2
    )
    table.file_scroll.setValue(0)
    table.file_scroll.setValue(table.file_scroll.maximum())
    QApplication.processEvents()
    assert h.selection_geometry()[1] == rows
    QTest.keyClick(table, Qt.Key.Key_End, Qt.KeyboardModifier.ControlModifier)
    assert h.selected_offset() == len(h.model.doc.data) - 2
