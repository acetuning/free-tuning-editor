"""Acceptance through the native workbench and the shipped teaching files."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from tunersbay import workbench as wb
from tunersbay.app import configure
from tunersbay.definitions import load_definitions
from tunersbay.detection import detect_maps
from tunersbay.picker import MapPicker

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


@pytest.fixture
def window():
    app = QApplication.instance() or QApplication([])
    configure(app)
    w = wb.Workbench()
    w.show()
    app.processEvents()
    yield w
    w.doc.mark_saved()
    w.close()


def test_workshop_lifecycle(window, tmp_path):
    w = window
    assert w.heading.text() == "Load response"
    ix = w.editor.model.index(0, 0)
    assert w.editor.model.setData(ix, "91", Qt.ItemDataRole.EditRole)
    assert w.doc.data[0x82:0x84] == b"\x8e\x03" and w.doc.dirty
    w.show_address()
    assert w.tabs.currentWidget() == w.hex
    assert w.hex.selected_offset() == 0x82
    w.hex.source.setCurrentText("Original")
    hx = w.hex.table.currentIndex()
    assert w.hex.model.data(hx, Qt.ItemDataRole.DisplayRole) == "0384"
    assert not w.hex.model.flags(hx) & Qt.ItemFlag.ItemIsEditable
    w.hex.source.setCurrentText("Difference")
    assert (
        w.hex.model.data(w.hex.table.currentIndex(), Qt.ItemDataRole.DisplayRole)
        == "+10"
    )
    w.hex.source.setCurrentText("Working")
    assert w.hex.overview.changed_ranges() == [(0x82, 0x83)]
    w.undo_action.trigger()
    assert w.doc.data == w.doc.original
    w.redo_action.trigger()
    project = tmp_path / "Editing lesson.tbproj"
    with patch.object(
        wb.QFileDialog, "getSaveFileName", return_value=(str(project), "")
    ):
        assert w.save(True)
    w.open_path(project)
    assert not w.doc.dirty and w.doc.data[0x82:0x84] == b"\x8e\x03"
    assert len(w.maps) == 3 and w.maps[0].x.offset == 0x66
    out = tmp_path / "Edited.bin"
    with patch.object(wb.QFileDialog, "getSaveFileName", return_value=(str(out), "")):
        w.export_bin()
    assert out.read_bytes() == (EXAMPLES / "Workshop-edited.bin").read_bytes()


def test_rectangular_selection_to_map_and_history(window):
    w = window
    w.open_path(EXAMPLES / "Workshop.bin")
    h = w.hex
    w.tabs.setCurrentWidget(h)
    h.col_count.setValue(8)
    start = h.model.index(8, 1)
    end = h.model.index(9, 3)
    h.table.selectionModel().select(
        QItemSelection(start, end), QItemSelectionModel.SelectionFlag.ClearAndSelect
    )
    assert h.selection_geometry() == (130, 2, 3, 16)
    with patch.object(
        wb.MapPropertiesDialog, "exec", return_value=QDialog.DialogCode.Accepted
    ):
        w.create_map()
    m = w.maps[0]
    assert (m.offset, m.rows, m.cols, m.row_stride) == (130, 2, 3, 16)
    assert m.cell_offset(1, 0) == 146
    w.doc.undo()
    assert not w.maps and w.tabs.currentWidget() == h and not w.tabs.isTabEnabled(0)
    w.doc.redo()
    assert w.maps == (m,)


def test_native_recognition_and_definition_review(window):
    w = window
    w.open_path(EXAMPLES / "Workshop.bin")
    candidates = detect_maps(w.doc.data)
    assert any(
        (c.definition.offset, c.definition.rows, c.definition.cols) == (0x82, 11, 14)
        for c in candidates
    )
    result = load_definitions(EXAMPLES / "workshop.a2l", w.doc.data)
    assert not result.warnings and len(result.maps) == 3
    picker = MapPicker("Import", result.maps, w.doc.data)
    picker.filter("Load")
    picker.check_filtered(True)
    chosen = picker.selection()
    assert len(chosen) == 1 and chosen[0].offset == 130
    assert (
        chosen[0].x.value(w.doc.data, 0) == 40
        and chosen[0].y.value(w.doc.data, 0) == 1000
    )
    assert chosen[0].value(w.doc.data, 0, 0) == 90
    with (
        patch.object(wb.MapPicker, "exec", return_value=QDialog.DialogCode.Accepted),
        patch.object(wb.MapPicker, "selection", return_value=chosen),
    ):
        w.pick("Import maps", result.maps)
        w.pick("Import maps", result.maps)
    assert len(w.maps) == 1
    assert w.doc.original == w.doc.data
    w.doc.undo()
    assert len(w.maps) == 0


def test_save_pending_cell_and_navigate_odd_offset(window, tmp_path):
    w = window
    table = w.editor.table
    index = w.editor.model.index(0, 0)
    table.setCurrentIndex(index)
    table.edit(index)
    field = table.indexWidget(index)
    assert field is not None
    field.setText("145")
    w.path = tmp_path / "pending.tbproj"
    assert w.save()
    w.open_path(w.path)
    assert w.maps[0].value(w.doc.data, 0, 0) == 145
    w.hex.goto(0x83)
    assert w.hex.model.width == 1 and w.hex.selected_offset() == 0x83
    w.filter.setText("no match in the workshop")
    assert w.current_index() == -1 and not w.tabs.isTabEnabled(0)
    assert w.editor.model.rowCount() == 0
    w.filter.clear()
    assert w.current_index() == 0 and w.editor.model.rowCount() == 11


def wait_for_analysis(window):
    for _ in range(500):
        if not window.jobs:
            return
        QTest.qWait(10)
    pytest.fail("Background analysis did not finish")


def test_automatic_gallery_previews_and_adds_workshop_map(window):
    w = window
    w.open_path(EXAMPLES / "Workshop.bin")
    assert w.tabs.currentWidget() == w.gallery and not w.maps
    wait_for_analysis(w)
    w.gallery.query.setText("11x14")
    candidate = w.gallery.current_definition()
    assert candidate is not None and candidate.offset == 0x82
    assert w.gallery.plot.definition == candidate
    w.gallery.locate.click()
    assert w.tabs.currentWidget() is w.hex.wave_page
    assert w.hex.waveform_bounds() == (0x82, 0x1B6)
    assert w.hex.waveform_definition() == candidate
    w.scan()
    assert not w.jobs
    w.gallery.add.click()
    assert w.maps == (candidate,) and w.tabs.currentWidget() == w.editor
    w.scan()
    assert not w.gallery.add.isEnabled()
    w.gallery.open_map.click()
    assert w.tabs.currentWidget() == w.editor
    assert bytes(w.doc.data) == w.doc.original


def test_waveform_adds_exact_range_in_one_undo_step(window):
    w = window
    w.open_path(EXAMPLES / "Workshop.bin")
    wait_for_analysis(w)
    w.show_waveform()
    wave = w.hex.wave_page
    wave.type_box.setCurrentText("u16")
    wave.first.setText("82")
    wave.last.setText("1B4")
    wave.apply_addresses()
    assert w.hex.waveform_bounds() == (130, 438)
    QTest.keyClick(wave, Qt.Key.Key_K)
    assert len(w.maps) == 1 and w.tabs.currentWidget() is w.editor
    assert (w.maps[0].offset, w.maps[0].end) == (130, 438)
    w.undo_action.trigger()
    assert not w.maps and not w.doc.dirty and w.doc.data == w.doc.original


def test_embedded_definitions_are_browsable_without_an_import_dialog(window, tmp_path):
    w = window
    doc, defs = wb.workshop()
    result = load_definitions(EXAMPLES / "workshop.a2l", doc.original)
    with (
        patch.object(wb, "open_image", return_value=doc),
        patch.object(wb, "load_definitions", return_value=result),
        patch.object(
            wb, "form_dialog", side_effect=AssertionError("Unexpected import prompt")
        ),
    ):
        w.open_path(tmp_path / "teacher.ols")
        wait_for_analysis(w)
    assert w.tabs.currentWidget() is w.gallery
    w.gallery.query.setText("Load_response")
    chosen = w.gallery.current_definition()
    assert chosen is not None and chosen.offset == defs[0].offset
    assert (
        len(
            [
                hit
                for hit in w.gallery.model.hits
                if hit.definition.offset == chosen.offset
            ]
        )
        == 1
    )
    assert not w.doc.dirty and not w.maps
    w.gallery.add.click()
    assert w.maps == (chosen,)


def test_late_scan_cannot_put_the_previous_image_in_the_gallery(window):
    from threading import Event

    w = window
    wait_for_analysis(w)
    entered, finish = Event(), Event()
    old_doc, old_defs = wb.workshop()
    new_doc, _ = wb.workshop()

    def controlled(image, *args, **kwargs):
        if image is old_doc.original:
            entered.set()
            assert finish.wait(5)
            return [wb.Candidate(old_defs[0], 0.9, "Old image")]
        return []

    with patch.object(wb, "detect_maps", side_effect=controlled):
        w.set_document(old_doc, [])
        try:
            assert entered.wait(2)
            w.set_document(new_doc, [])
        finally:
            finish.set()
        wait_for_analysis(w)
    assert w.doc is new_doc and not w.gallery.model.hits


def test_aligning_rows_preserves_odd_word_addresses(window):
    h = window.hex
    h.goto(0x83)
    window.align_rows(False)
    h.bits.setCurrentIndex(1)
    assert h.table.currentIndex().column() == 0 and h.selected_offset() == 0x83
    ix = h.table.currentIndex()
    before = bytes(window.doc.data)
    assert h.model.setData(ix, "1234", Qt.ItemDataRole.EditRole)
    assert window.doc.data[0x83:0x85] == bytes.fromhex("34 12")
    assert (
        window.doc.data[:0x83] == before[:0x83]
        and window.doc.data[0x85:] == before[0x85:]
    )
    h.goto(0)
    assert h.selected_offset() == 0 and h.bits.currentIndex() == 0
    window.align_rows(True)
    assert h.model.first == 0


def test_window_can_close_while_a_scan_is_still_running(window):
    from threading import Event, Timer

    w = window
    wait_for_analysis(w)
    entered, finish = Event(), Event()

    def detector(*args, **kwargs):
        entered.set()
        assert finish.wait(3)
        raise ValueError("Closing while engine reports an error")

    with (
        patch.object(wb, "detect_maps", side_effect=detector),
        patch.object(w.gallery, "set_error") as failed,
    ):
        w.set_document(wb.workshop()[0], [])
        assert entered.wait(2)
        release = Timer(0.03, finish.set)
        release.start()
        assert w.close()
        release.join()
        QApplication.processEvents()
        assert not w.jobs
        failed.assert_not_called()
