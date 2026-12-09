import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu

from tunersbay.document import Document
from tunersbay.file_waveform import envelope, samples_from
from tunersbay.hexview import HexView
from tunersbay.maps import Axis, MapDef
from tunersbay.sample import workshop


@pytest.fixture
def waveform():
    app = QApplication.instance() or QApplication([])
    h = HexView()
    doc, _ = workshop()
    h.set_document(doc)
    w = h.wave_page
    w.resize(980, 540)
    w.show()
    app.processEvents()
    yield h, w
    w.close()
    h.close()


def click_sample(page, sample, modifiers=Qt.KeyboardModifier.NoModifier):
    point = page.canvas.point_for(sample)
    assert point is not None
    QTest.mouseClick(page.canvas, Qt.MouseButton.LeftButton, modifiers, point.toPoint())


def test_full_file_jumps_preserve_first_click_and_allow_reverse(waveform):
    h, w = waveform
    assert w.start == 0 and w.count == 2048
    # Show each sample at a separate pixel before picking exact endpoints.
    w.zoom(0.25)
    w.nav.setText("0x1FFC")
    w.go_to_address()
    click_sample(w, 4094)
    assert w.pending and w.bounds() == (8188, 8190)
    assert h.waveform_definition() is None and not w.create.isEnabled()
    w.nav.setText("0x82")
    w.go_to_address()
    assert w.pending and w.start <= 65 < w.start + w.count
    click_sample(w, 65)
    assert not w.pending and h.waveform_bounds() == (130, 8190)
    d = h.waveform_definition()
    assert d.offset == 130 and d.end == 8190
    assert d.rows * d.cols == 4030 and d.width == 2
    assert w.first.text() == "0x1FFC" and w.last.text() == "0x82"
    w.zoom_selection()
    assert (w.start, w.count) == (65, 4030)


def test_drag_across_trace_rows_infers_full_teaching_surface(waveform):
    _, w = waveform
    w.set_window(50, 210)
    w.lanes.setCurrentText("4")
    p0 = w.canvas.point_for(65).toPoint()
    p1 = w.canvas.point_for(218).toPoint()
    assert p0.y() < p1.y()
    QTest.mousePress(
        w.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p1
    )
    QTest.mouseMove(w.canvas, p0)
    QTest.mouseRelease(
        w.canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, p0
    )
    m = w.definition()
    assert (m.offset, m.end, m.rows, m.cols) == (0x82, 0x1B6, 11, 14)
    assert (m.x.offset, m.y.offset) == (None, None)
    w.shapes.setCurrentIndex(w.shapes.findText("7 × 22"))
    assert (w.definition().rows, w.definition().cols) == (7, 22)
    assert (w.definition().offset, w.definition().end) == w.bounds()


def test_default_scale_and_user_zoom_survive_navigation(waveform):
    h, w = waveform
    h.set_document(Document(bytes(2 * 1024 * 1024)))
    assert (w.start, w.count, w.width_bytes()) == (0, 2048, 2)
    w.nav.setText("0x1D5314")
    w.go_to_address()
    assert w.count == 2048 and w.offset(w.start) <= 0x1D5314 < w.offset(
        w.start + w.count
    )
    w.zoom(0.5)
    w.order.setCurrentIndex(1)
    assert w.count == 1024
    w.first.setText("0x83")
    w.last.setText("0x113")
    w.apply_addresses()
    assert w.count == 1024 and w.origin == 1
    d = MapDef("Located", 0x1D5314, 8, 8, "u16", "big")
    w.focus_map(d)
    assert w.count == 1024 and w.definition() == d
    w.zoom_selection()
    assert w.count == 64
    h.set_document(Document(bytes(64)))
    assert w.count == 32
    h.set_document(Document(bytes(8192)))
    assert w.count == 2048


def test_direct_hex_bounds_edit_primes_keep_all_samples_and_table_rect(waveform):
    h, w = waveform
    w.first.setText("0x83")
    w.last.setText("0x113")
    w.apply_addresses()
    assert w.origin == 1 and w.bounds() == (0x83, 0x115) and w.definition().cols == 73
    old = w.bounds()
    w.last.setText("0x114")
    w.apply_addresses()
    assert w.bounds() == old and "same alignment" in w.summary.text()
    h.col_count.setValue(8)
    h.table.selectionModel().select(
        QItemSelection(h.model.index(8, 1), h.model.index(9, 3)),
        QItemSelectionModel.SelectionFlag.ClearAndSelect,
    )
    assert h.selection_geometry() == (130, 2, 3, 16)
    assert w.bounds() == old


def test_candidate_focus_keeps_encoding_geometry_axes_and_permits_endpoint_edit(
    waveform,
):
    h, w = waveform
    m = MapDef(
        "Mapped",
        139,
        3,
        4,
        dtype="i16",
        endian="big",
        factor=0.25,
        bias=-1,
        x=Axis("X", values=(1, 3, 5, 7)),
        y=Axis(offset=29),
    )
    h.set_candidates([m])
    h.show_waveform_range(m)
    assert w.endian() == "big" and w.dtype() == "i16" and w.origin == 1
    assert w.definition() == m and w.bounds() == (139, 163)
    assert list(w.candidates_in(140, 150)) == [m]
    w.zoom_selection()
    click_sample(w, w.cursor - 1, Qt.KeyboardModifier.ShiftModifier)
    assert w.definition().end == 161 and w.definition() != m
    # Odd byte padding between 16-bit rows still retains the complete candidate layout.
    odd = MapDef("Padded", 411, 2, 2, dtype="i16", endian="big", row_stride=7)
    h.show_waveform_range(odd)
    assert w.bounds() == (411, 422) and w.definition() == odd


def test_button_context_and_k_apply_via_native_workbench(waveform):
    h, w = waveform
    w.first.setText("0x82")
    w.last.setText("0x1B4")
    w.apply_addresses()
    requests = []
    h.createRequested.connect(lambda: requests.append(w.bounds()))
    QTest.mouseClick(w.create, Qt.MouseButton.LeftButton)
    p = w.canvas.point_for(w.anchor).toPoint()

    def pick_first():
        menu = QApplication.activePopupWidget()
        if isinstance(menu, QMenu):
            menu.actions()[0].trigger()
            menu.close()

    QTimer.singleShot(0, pick_first)
    w.canvas.contextMenuEvent(
        QContextMenuEvent(QContextMenuEvent.Reason.Mouse, p, w.canvas.mapToGlobal(p))
    )
    assert requests == [(130, 438), (130, 438)]
    from tunersbay.workbench import Workbench

    wb = Workbench()
    wb.show()
    try:
        wb.open_path(Path(__file__).resolve().parents[1] / "examples/Workshop.bin")
        page = wb.hex.wave_page
        wb.tabs.setCurrentWidget(page)
        page.first.setText("82")
        page.last.setText("1B4")
        page.apply_addresses()
        page.canvas.setFocus()
        wb.activateWindow()
        QApplication.processEvents()
        QTest.keyClick(page.canvas, Qt.Key.Key_K)
        QApplication.processEvents()
        assert len(wb.maps) == 1
        m = wb.maps[0]
        assert (m.offset, m.end, m.rows, m.cols) == (130, 438, 11, 14)
        assert wb.doc.undo() and not wb.maps
    finally:
        wb.doc.mark_saved()
        wb.close()


def test_zoomed_out_waveform_preserves_one_sample_spike_and_endianness(waveform):
    h, w = waveform
    data = bytearray(131072)
    data[81422:81424] = b"\x7f\xff"
    h.set_document(Document(data))
    w.order.setCurrentIndex(1)
    w.fit_file()
    img = w.canvas.grab()
    assert not img.isNull() and w.count == 65536
    graph = w.canvas.traces["graphs"][0][0][1]
    assert max(high for _, _, high in graph) == 32767
    signed = samples_from(b"\xfb\xff\x01\x00", 0, "i16", "little")
    assert list(signed) == [-5, 1] and envelope(signed, 0, 2, 1, False) == [
        (0.5, -5, 1)
    ]
    h.set_document(Document(b"\x01"))
    assert w.total() == 0 and w.bounds() is None
    w.type_box.setCurrentText("u8")
    assert w.total() == 1
    click_sample(w, 0)
    click_sample(w, 0)
    assert w.definition().end == 1


def test_hex_overview_keeps_every_changed_byte_and_wraps_after_undo(waveform):
    from tunersbay.changes import differences

    h, _ = waveform
    data = bytes(range(256)) * 2048
    doc = Document(data)
    h.set_document(doc)
    overview = h.overview
    assert overview.next_change(0, 1) is None
    modified = bytearray(data)
    modified[::2] = bytes(modified[::2]).translate(bytes(255 - i for i in range(256)))
    doc.write(0, modified)
    assert overview.marker_pixels(637) == [(0, 637)]
    assert overview.next_change(524285, 1) == 524286
    assert overview.next_change(524286, 1) == 0
    assert overview.next_change(0, -1) == 524286
    assert overview.next_change(524286, -1) == 524284
    doc.undo()
    assert overview.marker_pixels(637) == []
    doc.apply_writes([(0, b"xyz"), (80001, b"h"), (len(data) - 1, b"z")])
    assert overview.changed_ranges() == [
        (e.offset, e.offset + len(e.after)) for e in differences(data, doc.data)
    ]
    assert overview.next_change(1, -1) == 0
    assert overview.next_change(0, -1) == len(data) - 1
    assert overview.next_change(len(data) - 1, 1) == 0
    # Hidden tab: two byte edits with no paint between must invalidate both.
    doc.undo()
    doc.write(3501, b"x")
    assert overview.changed_ranges() == [(3501, 3502)]


def test_waveform_cache_keeps_exact_peaks_after_writes_pan_and_hidden_undo(waveform):
    import random

    h, page = waveform
    raw = random.Random(71).randbytes(1024 * 1024)
    doc = Document(raw)
    h.set_document(doc)
    page.order.setCurrentIndex(1)
    page.set_window(50, page.total() - 170)
    before = page.canvas.grab().toImage()
    original_cached = page.canvas.traces["raster"].cacheKey()
    page.anchor, page.cursor, page.pending = 3000, 6000, False
    page.update_selection(final=True)
    assert page.canvas.grab().toImage() != before
    assert page.canvas.traces["raster"].cacheKey() == original_cached
    for change in (1660, 100008):
        doc.write(change, b"\xff\xff\x00\x00")
        h.refresh()
        page.canvas.grab()
        start, count, box = next(page.canvas.lanes())
        current = page.canvas.traces["graphs"][0][-1][1]
        assert current == envelope(
            samples_from(doc.data, page.origin, "u16", "big"),
            start,
            count,
            int(box.width()) + 1,
            False,
        )
    doc.undo()
    doc.undo()
    page.set_window(520, page.total() - 3000)
    page.canvas.grab()
    start, count, box = next(page.canvas.lanes())
    assert page.canvas.traces["graphs"][0][-1][1] == envelope(
        samples_from(raw, 0, "u16", "big"), start, count, int(box.width()) + 1, False
    )


def test_hexdump_splitter_retains_user_ratio_and_selected_tabs_paint_visible_rows(
    waveform, monkeypatch
):
    from PySide6.QtWidgets import QTabWidget, QWidget

    from tunersbay.hexview import HexModel

    h, _ = waveform
    tabs = QTabWidget()
    tabs.addTab(h, "Hexdump")
    other = QWidget()
    tabs.addTab(other, "Other")
    doc = Document(bytes(2097152))
    h.set_document(doc)
    tabs.resize(1000, 620)
    tabs.show()
    QApplication.processEvents()
    sizes = h.splitter.sizes()
    assert 0.27 <= sizes[1] / sum(sizes) <= 0.39
    h.splitter.setSizes([280, 310])
    QApplication.processEvents()
    original = h.splitter.sizes()
    tabs.resize(1280, 920)
    QApplication.processEvents()
    resized = h.splitter.sizes()
    assert abs(original[1] / sum(original) - resized[1] / sum(resized)) < 0.035
    calls = 0
    original_flags = HexModel.flags

    def counted(self, index):
        nonlocal calls
        calls += 1
        return original_flags(self, index)

    monkeypatch.setattr(HexModel, "flags", counted)
    h.table.selectAll()
    QApplication.processEvents()
    tabs.setCurrentWidget(other)
    QApplication.processEvents()
    tabs.setCurrentWidget(h)
    QApplication.processEvents()
    assert calls < 12000
    assert h.splitter.sizes() == resized
    tabs.removeTab(tabs.indexOf(h))
    h.setParent(None)
    tabs.close()


def test_lower_signal_marks_only_intersecting_potential_maps_and_clears_on_reopen(
    waveform,
):
    h, _ = waveform
    h.resize(1080, 620)
    h.show()
    h.goto(0x1000)
    QApplication.processEvents()
    plain = h.wave.grab().toImage()
    first = h.wave.start
    step = h.model.width
    end = first + h.wave.count * step
    assert first >= 16 and end < len(h.model.doc.data) - 40
    left = MapDef("Continues into view", first - 12, 1, 16, dtype="u8")
    right = MapDef("Continues beyond view", end - 10, 1, 26, dtype="u8")
    outside = MapDef("Beyond viewport", end + 10, 1, 8, dtype="u8")
    h.set_candidates([outside])
    assert h.wave.grab().toImage() == plain
    h.set_candidates([left, right, outside])
    after = h.wave.grab().toImage()
    assert after != plain
    assert "Continues into view" in h.wave.candidate_tip(first)
    from unittest.mock import patch

    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QHelpEvent

    point = QPoint(9, 45)
    with patch("tunersbay.hexview.QToolTip") as tooltip:
        assert QApplication.sendEvent(
            h.wave, QHelpEvent(QEvent.Type.ToolTip, point, h.wave.mapToGlobal(point))
        )
        assert "Continues into view" in tooltip.showText.call_args.args[1]
    assert "Continues beyond view" in h.wave.candidate_tip(end - step)
    assert not h.wave.candidate_tip(first + 24)
    assert all(after.pixelColor(10, y) == plain.pixelColor(10, y) for y in range(2, 15))
    h.set_document(Document(bytes(8192)))
    QApplication.processEvents()
    assert not h.wave.candidate_tip(first) and not list(
        h.wave_page.candidates_in(0, 8192)
    )
