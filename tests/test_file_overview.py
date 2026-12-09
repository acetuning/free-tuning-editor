import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QPoint, Qt, QTimer
from PySide6.QtGui import QContextMenuEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QMenu, QTabWidget

from tunersbay.document import Document
from tunersbay.hexview import HexView
from tunersbay.maps import MapDef
from tunersbay.plot_colors import AREA, EDITED, MAP, OUTSIDE_AREA


@pytest.fixture
def views():
    app = QApplication.instance() or QApplication([])
    window = QTabWidget()
    view = HexView()
    window.addTab(view, "Hexdump")
    window.addTab(view.wave_page, "Binary 2D")
    doc = Document(bytes(range(256)) * 512)
    view.set_document(doc)
    window.resize(980, 570)
    window.show()
    app.processEvents()
    yield window, view, doc
    window.close()


def point(bar, fraction):
    return QPoint(round(fraction * (bar.width() - 1)), 25)


def test_shared_area_map_and_diff_tracks_use_file_coordinates(views):
    window, h, doc = views
    size = len(doc.data)
    h.set_data_areas(
        [
            (size // 4, size // 2),
            (size // 2 - 20, size // 2 + 20),
            (-12, 0),
            (size + 8, size + 22),
        ]
    )
    h.overview.set_maps([MapDef("Saved", size * 3 // 8, 64, 64, "u8")])
    doc.write(size * 7 // 8, bytes([255]) * 1024)
    a, b = h.overview, h.wave_page.overview
    assert a.model is b.model
    assert a.model.data_areas == ((size // 4, size // 2 + 20),)
    assert a.marker_pixels(800) is b.marker_pixels(800)
    assert a.model.span_tracks(800, size) is b.model.span_tracks(800, size)
    for tab, bar in ((h, a), (h.wave_page, b)):
        window.setCurrentWidget(tab)
        QApplication.processEvents()
        assert bar.isVisible()
        assert "Data area 0x8000–0x10013" in bar.tooltip_at(point(bar, 0.3).x())
        assert "Outside reported data areas" in bar.tooltip_at(point(bar, 0.6).x())
        assert bar.address_at(0) == 0 and bar.address_at(bar.width() - 1) == size - 1
        image = bar.grab().toImage()

        def color(fraction, y, image=image, bar=bar):
            ratio = image.devicePixelRatio()
            return image.pixelColor(
                round(point(bar, fraction).x() * ratio), round(y * ratio)
            )

        assert color(0.3, 26) == AREA
        assert color(0.6, 26) == OUTSIDE_AREA
        assert color(0.39, 22) == MAP
        assert color(0.879, 29) == EDITED
    h.set_document(Document(b"123"))
    assert a.model.data_areas == () and a.model.map_spans == ()


def test_hexdump_click_and_drag_preserve_columns_width_and_visible_extent(views):
    _, h, doc = views
    bar = h.overview
    h.bits.setCurrentIndex(2)
    h.col_count.setValue(19)
    before = bar.view_range()
    p = point(bar, 0.65)
    target = bar.address_at(p.x())
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=p)
    after = bar.view_range()
    assert after[0] <= target < after[1]
    assert after[1] - after[0] == before[1] - before[0]
    assert h.selected_offset() <= target < h.selected_offset() + 4
    assert (h.model.width, h.model.columns) == (4, 19)
    end = QPoint(bar.width() - 1, 25)
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=p)
    QTest.mouseMove(bar, end)
    assert h.selected_offset() == len(doc.data) - 4
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=end)
    assert bar.view_range()[1] == len(doc.data)


def test_binary_2d_bar_preserves_zoom_encoding_and_pending_selection(views):
    window, h, _ = views
    w, bar = h.wave_page, h.wave_page.overview
    window.setCurrentWidget(w)
    QApplication.processEvents()
    w.type_box.setCurrentText("u32")
    w.set_window(80, 150)
    selected = w.canvas.point_for(107)
    QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, pos=selected.toPoint())
    assert w.pending
    old_bounds = w.bounds()
    p1, p2 = point(bar, 0.2), point(bar, 0.74)
    QTest.mousePress(bar, Qt.MouseButton.LeftButton, pos=p1)
    first = w.start
    QTest.mouseMove(bar, p2)
    assert w.start > first
    assert w.count == 150 and w.dtype() == "u32" and w.bounds() == old_bounds
    assert bar.cursor_offset() == bar.address_at(p2.x()) // 4 * 4
    QTest.mouseRelease(bar, Qt.MouseButton.LeftButton, pos=p2)
    low, high = bar.view_range()
    assert high - low == 600 and low <= bar.cursor_offset() < high
    assert w.pending and w.bounds() == old_bounds
    QTest.mouseClick(bar, Qt.MouseButton.LeftButton, pos=QPoint(0, 25))
    assert w.start == 0 and w.count == 150


def test_binary_map_click_label_track_signal_drag_and_context(views):
    window, h, _ = views
    w, canvas = h.wave_page, h.wave_page.canvas
    window.setCurrentWidget(w)
    m = MapDef("Example", 40, 4, 12, "u8")
    h.set_candidates([m])
    w.type_box.setCurrentText("u8")
    w.set_window(0, 200)
    QApplication.processEvents()
    opened, contexts = [], []
    w.mapOpenRequested.connect(opened.append)
    w.mapContextRequested.connect(lambda d, point: contexts.append((d, point)))

    def at(sample):
        return canvas.point_for(sample).toPoint()

    label = canvas.map_labels[0][0].center().toPoint()
    box = next(canvas.lanes())[2]
    track = QPoint(at(65).x(), int(box.top() - 4))
    for pos in (at(65), label, track):
        QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=pos)
        assert opened[-1] == m and w.bounds() is None
    assert len(opened) == 3
    context = QContextMenuEvent(
        QContextMenuEvent.Reason.Mouse, track, canvas.mapToGlobal(track)
    )
    QApplication.sendEvent(canvas, context)
    assert contexts == [(m, canvas.mapToGlobal(track))]
    QTest.mousePress(canvas, Qt.MouseButton.LeftButton, pos=at(55))
    QTest.mouseMove(canvas, at(95))
    QTest.mouseRelease(canvas, Qt.MouseButton.LeftButton, pos=at(95))
    assert w.bounds() == (55, 96) and not w.pending and len(opened) == 3
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=at(12))
    assert w.pending
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=at(65))
    assert w.bounds() == (12, 66) and not w.pending
    QTest.mouseClick(
        canvas, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier, at(72)
    )
    assert w.bounds() == (12, 73) and len(opened) == 3


def test_overlap_chooser_and_single_pixel_map_markers(views):
    window, h, _ = views
    w, canvas = h.wave_page, h.wave_page.canvas
    window.setCurrentWidget(w)
    w.type_box.setCurrentText("u8")
    w.set_window(0, 60_000)
    m = MapDef("First", 30_003, dtype="u8")
    other = MapDef("Second", 30_003, 1, 2, "u8")
    h.set_candidates([m, other])
    QApplication.processEvents()
    chosen, contexts, menu_text = [], [], []
    w.mapOpenRequested.connect(chosen.append)
    w.mapContextRequested.connect(lambda definition, point: contexts.append(definition))

    def choose():
        menu = QApplication.activePopupWidget()
        if isinstance(menu, QMenu):
            menu_text.append([action.text() for action in menu.actions()])
            menu.setActiveAction(menu.actions()[1])
            QTest.keyClick(menu, Qt.Key.Key_Return)

    box = next(canvas.lanes())[2]
    point = QPoint(int(canvas.point_for(30_003).x()), int(box.top() - 4))
    QTimer.singleShot(25, choose)
    QTest.mouseClick(canvas, Qt.MouseButton.LeftButton, pos=point)
    QTimer.singleShot(25, choose)
    QApplication.sendEvent(
        canvas,
        QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, point, canvas.mapToGlobal(point)
        ),
    )
    assert chosen == [other] and contexts == [other]
    assert (
        len(menu_text) == 2
        and "First" in menu_text[0][0]
        and "0x7533" in menu_text[0][1]
    )
    assert w.bounds() is None


def test_mini_signal_label_trace_track_context_and_jump_outside_maps(views):
    _, h, _ = views
    h.bits.setCurrentIndex(0)
    m = MapDef("Small map", 20, 2, 15, "u8")
    h.set_candidates([m])
    QApplication.processEvents()
    mini = h.wave
    box = mini.plot_box()

    def at(sample, y):
        return QPoint(
            round(box.left() + (sample - mini.start) * box.width() / (mini.count - 1)),
            round(y),
        )

    assert mini.map_labels
    label = mini.map_labels[0][0].center().toPoint()
    opened, contexts = [], []
    h.wave_page.mapOpenRequested.connect(opened.append)
    h.wave_page.mapContextRequested.connect(
        lambda definition, point: contexts.append((definition, point))
    )
    for p in (at(35, box.center().y()), at(35, box.top() - 2), label):
        QTest.mouseClick(mini, Qt.MouseButton.LeftButton, pos=p)
    assert opened == [m, m, m]
    QApplication.sendEvent(
        mini,
        QContextMenuEvent(
            QContextMenuEvent.Reason.Mouse, label, mini.mapToGlobal(label)
        ),
    )
    assert contexts == [(m, mini.mapToGlobal(label))]
    QTest.mouseClick(mini, Qt.MouseButton.LeftButton, pos=at(5, box.center().y()))
    assert h.selected_offset() == 5 and len(opened) == 3
