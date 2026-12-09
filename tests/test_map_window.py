import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tunersbay.document import Document
from tunersbay.map_window import changed_cell
from tunersbay.maps import MapDef
from tunersbay.workbench import Workbench


@pytest.fixture
def project():
    app = QApplication.instance() or QApplication([])
    wb = Workbench()
    wb.resize(1280, 800)
    wb.show()
    wb.show_waveform()
    app.processEvents()
    yield wb
    wb.finish_jobs()
    wb.doc.mark_saved()
    wb.close()
    app.processEvents()


def test_candidate_popup_previews_applies_and_undoes_without_writing_binary(project):
    wb = project
    wave = wb.hex.wave_page
    original = bytes(wb.doc.data)
    zoom = wave.count
    potential = MapDef("Trial", 0x500, 3, 5)
    wave.mapOpenRequested.emit(potential)
    (popup,) = wb.map_windows
    assert popup.isVisible() and not popup.isModal()
    assert wb.open_map_window(potential) is popup
    assert not wb.doc.dirty and not popup.registered
    QTest.keyClick(popup, Qt.Key.Key_Right)
    assert popup.editor.model.columnCount() == 6
    QTest.keyClick(popup.editor.preview, Qt.Key.Key_Up)
    assert popup.editor.model.rowCount() == 4
    assert popup.editor.preview.definition == popup.dimensions.definition
    assert wb.tabs.currentWidget() is wave and wave.count == zoom
    popup.apply_button.click()
    saved = popup.base
    assert saved in wb.maps and saved.cols == 6 and saved.rows == 4
    assert not popup.apply_button.isEnabled() and popup.registered
    assert bytes(wb.doc.data) == original and wb.tabs.currentWidget() is wave
    wb.doc.undo()
    assert saved not in wb.maps and not wb.map_windows


def test_popup_edits_the_shared_document_and_tracks_map_removal(project):
    wb = project
    first, second = wb.maps[:2]
    popup = wb.open_map_window(first)
    other = wb.open_map_window(second)
    popup.dimensions.nudge(-1, 0)
    assert wb.maps[0].cols == first.cols
    popup.apply_button.click()
    assert wb.maps[0].cols == first.cols - 1
    assert len(wb.map_windows) == 2 and wb.open_map_window(wb.maps[0]) is popup
    index = popup.editor.model.index(2, 1)
    assert popup.editor.model.setData(index, "123")
    assert wb.maps[0].value(wb.doc.data, 2, 1) == 123
    assert first.value(wb.doc.data, 2, 1) == first.value(wb.doc.original, 2, 1)
    popup.navigate("first")
    assert popup.editor.table.currentIndex() == index
    popup.show_differences()
    assert (
        wb.tabs.currentWidget() is wb.hex
        and wb.hex.source.currentText() == "Difference"
    )
    wb.doc.undo()
    assert bytes(wb.doc.data) == wb.doc.original
    wb.set_document(Document(bytes(256)), [])
    assert not wb.map_windows and not popup.isVisible() and not other.isVisible()


@pytest.mark.parametrize("column_major", [False, True])
def test_difference_navigation_skips_padding_and_whole_multibyte_cells(column_major):
    d = MapDef("Padded", 3, 2, 3, row_stride=10, column_major=column_major)
    mask = bytearray(48)
    first, last = (0, 0), (1, 2)
    mask[d.cell_offset(*first) + 1] = mask[d.cell_offset(*last)] = mask[
        d.offset + 8
    ] = 1
    assert changed_cell(d, mask, None, "first") == first
    assert changed_cell(d, mask, None, "last") == last
    assert changed_cell(d, mask, first, "next") == last
    assert changed_cell(d, mask, last, "previous") == first
    assert changed_cell(d, mask, first, "previous") is None
    assert changed_cell(d, mask, last, "next") is None
