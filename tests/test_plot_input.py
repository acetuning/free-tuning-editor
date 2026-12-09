"""Pointer scrolling and keyboard zoom use separate Qt input paths."""

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QEvent, QPoint, QPointF, Qt
from PySide6.QtGui import QKeyEvent, QNativeGestureEvent, QPointingDevice, QWheelEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tunersbay.document import Document
from tunersbay.file_waveform import FileWaveform
from tunersbay.map_plot import MapPlot
from tunersbay.map_ui import MapEditor
from tunersbay.maps import MapDef

KEY = Qt.Key
MOD = Qt.KeyboardModifier


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def wave(app):
    page = FileWaveform()
    page.resize(980, 540)
    page.set_document(Document(bytes(131072)))
    page.show()
    app.processEvents()
    page.set_window(8500, 2048)
    yield page
    page.close()


def wheel(
    widget,
    pixels=(0, 0),
    angle=(0, 0),
    mods=MOD.NoModifier,
    phase=Qt.ScrollPhase.ScrollUpdate,
    inverted=False,
):
    pos = widget.rect().center()
    e = QWheelEvent(
        QPointF(pos),
        QPointF(widget.mapToGlobal(pos)),
        QPoint(*pixels),
        QPoint(*angle),
        Qt.MouseButton.NoButton,
        mods,
        phase,
        inverted,
    )
    QApplication.sendEvent(widget, e)
    return e


def native(widget, kind, value=0, delta=(0, 0)):
    pos = QPointF(widget.rect().center())
    e = QNativeGestureEvent(
        kind,
        QPointingDevice.primaryPointingDevice(),
        2,
        pos,
        pos,
        pos,
        value,
        QPointF(*delta),
    )
    QApplication.sendEvent(widget, e)
    return e


def key(widget, k, mods):
    QApplication.sendEvent(widget, QKeyEvent(QEvent.Type.KeyPress, k, mods))


def test_trackpad_pixels_precede_notches_and_keep_endpoints(wave):
    p = wave
    p.anchor, p.cursor, p.pending = 8620, 8700, False
    p.update_selection(final=True)
    bounds = p.bounds()
    for _ in range(10):
        wheel(p.canvas, (0, -1), (0, -120), MOD.ControlModifier)
    scale = p.count / max(1, p.canvas.width() - 76)
    assert p.start == 8500 + int(10 * scale) and p.count == 2048
    assert p.bounds() == bounds
    start = p.start
    wheel(p.canvas, (-11, 1), (120, 0))
    assert p.start - start in (int(11 * scale), int(11 * scale) + 1)
    native(p.canvas, Qt.NativeGestureType.ZoomNativeGesture, 0.35)
    native(p.canvas, Qt.NativeGestureType.SmartZoomNativeGesture, 1)
    assert p.count == 2048
    before = p.start
    native(p.canvas, Qt.NativeGestureType.PanNativeGesture, delta=(0, -24))
    assert p.start > before and p.count == 2048


def test_small_deltas_accumulate_in_the_zoomed_graph_and_reverse_at_boundary(wave):
    p = wave
    p.set_window(300, 40)
    for _ in range(40):
        wheel(p.canvas, (0, -1))
    assert 301 <= p.start <= 302 and p.count == 40
    p.set_window(0, 40)
    for _ in range(15):
        wheel(p.canvas, (0, 1))
    assert p.start == 0
    for _ in range(40):
        wheel(p.canvas, (0, -1))
    assert 1 <= p.start <= 2
    p.set_window(20000, 2048)
    wheel(p.canvas, angle=(0, 120), mods=MOD.ControlModifier)
    assert p.start < 20000 and p.count == 2048
    p.set_window(20000, 2048)
    wheel(p.canvas, angle=(0, 120), mods=MOD.NoModifier, inverted=True)
    assert p.start < 20000 and p.count == 2048


@pytest.mark.parametrize(
    "mods,keycode",
    [
        (MOD.ControlModifier, KEY.Key_Plus),
        (MOD.ControlModifier | MOD.ShiftModifier, KEY.Key_Equal),
        (MOD.ControlModifier | MOD.ShiftModifier, KEY.Key_Plus),
        (MOD.ControlModifier | MOD.KeypadModifier, KEY.Key_Plus),
    ],
)
def test_keyboard_zoom_and_minus_restore_pivot(wave, mods, keycode):
    p = wave
    p.cursor = p.anchor = 9200
    fraction = (p.cursor - p.start) / p.count
    key(p.canvas, keycode, mods)
    assert p.count == 1024 and abs((p.cursor - p.start) / p.count - fraction) < 0.002
    key(p.canvas, KEY.Key_Minus, MOD.ControlModifier | MOD.KeypadModifier)
    assert p.count == 2048 and abs((p.cursor - p.start) / p.count - fraction) < 0.002
    key(p.canvas, KEY.Key_Plus, MOD.NoModifier)
    assert p.count == 2048
    key(p.canvas, KEY.Key_Equal, MOD.AltModifier | MOD.ControlModifier)
    assert p.count == 2048
    key(p.canvas, KEY.Key_Plus, MOD.MetaModifier)
    assert p.count == (1024 if sys.platform == "darwin" else 2048)


def test_zoom_works_from_a_binary_control_and_preserves_pending_click(wave):
    p = wave
    p.anchor = p.cursor = 9300
    p.pending = True
    p.update_selection(final=True)
    for widget in (p.canvas, p.scroll, p.nav, p.lanes):
        p.set_window(8500, 2048)
        widget.setFocus()
        QTest.keyClick(widget, KEY.Key_Plus, MOD.ControlModifier)
        assert p.count == 1024 and p.pending and p.bounds() == (18600, 18602)


def test_surface_wheel_and_keyboard_focus_keep_cell_coordinates(app):
    image = bytes(range(100))
    editor = MapEditor()
    editor.set_map(MapDef("Plane", 0, 10, 10, "u8"), image)
    editor.tabs.setCurrentWidget(editor.surface)
    editor.resize(800, 550)
    editor.show()
    app.processEvents()
    p = editor.surface
    assert not p.grab().isNull()
    prior = p.marker_position(0, 0, 0)
    wheel(p, pixels=(8, -5), angle=(0, -120), mods=MOD.ControlModifier)
    p.grab()
    new = p.marker_position(0, 0, 0)
    assert (new.x() - prior.x(), new.y() - prior.y()) == pytest.approx((8, -5))
    assert p.zoom == 1 and p.selected == (0, 0)
    native(p, Qt.NativeGestureType.ZoomNativeGesture, 0.25)
    assert p.zoom == 1
    key(editor.tabs.tabBar(), KEY.Key_Equal, MOD.ControlModifier | MOD.ShiftModifier)
    assert p.zoom == pytest.approx(1.15)
    key(p, KEY.Key_Minus, MOD.ControlModifier | MOD.KeypadModifier)
    assert p.zoom == pytest.approx(1.0)
    QTest.mouseDClick(p, Qt.MouseButton.LeftButton)
    assert p.zoom == 1 and p.pan_offset.isNull()
    editor.close()


def test_curve_has_no_zoom_shortcut(app):
    plot = MapPlot(surface=True)
    plot.set_map(MapDef("Curve", 0, 1, 6, "u8"), bytes(range(6)), None)
    wheel(plot, angle=(0, -120), mods=MOD.ControlModifier)
    key(plot, KEY.Key_Plus, MOD.ControlModifier)
    assert plot.zoom == 1 and plot.pan_offset.isNull()
    plot.close()
