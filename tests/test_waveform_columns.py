import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolButton

from tunersbay.document import Document
from tunersbay.file_waveform import FileWaveform, row_guides
from tunersbay.maps import Axis, MapDef


@pytest.fixture
def page():
    app = QApplication.instance() or QApplication([])
    p = FileWaveform()
    p.resize(960, 600)
    p.set_document(Document(bytes(i % 149 for i in range(512))))
    p.show()
    app.processEvents()
    yield p
    p.close()


def select(page, a, b):
    page.first.setText(hex(a))
    page.last.setText(hex(b))
    page.apply_addresses()


def test_known_layout_survives_manual_preview_and_auto(page):
    m = MapDef(
        "Calibration",
        3,
        5,
        6,
        "u16",
        "big",
        factor=0.25,
        x=Axis(unit="rpm", offset=101),
    )
    page.focus_map(m)
    assert page.definition() is m and page.manual_columns.value() == 0
    QTest.keyClick(page.canvas, Qt.Key.Key_W)
    assert page.manual_columns.value() == 5
    assert (page.definition().rows, page.definition().cols) == (6, 5)
    assert page.bounds() == (m.offset, m.end)
    more = next(b for b in page.findChildren(QToolButton) if b.text() == "›")
    QTest.mouseClick(more, Qt.MouseButton.LeftButton)
    assert page.manual_columns.value() == 6 and page.definition() is m
    QTest.keyClick(page.canvas, Qt.Key.Key_M)
    assert page.manual_columns.value() == 7 and page.definition() is None
    auto = next(b for b in page.findChildren(QToolButton) if b.text() == "Auto")
    QTest.mouseClick(auto, Qt.MouseButton.LeftButton)
    assert page.manual_columns.value() == 0 and page.definition() is m
    page.manual_columns.setValue(19)
    page.focus_map(m)
    assert page.manual_columns.value() == 0 and page.definition() is m


def test_column_editor_applies_the_typed_count_before_the_shortcut(page):
    field = page.manual_columns.lineEdit()
    field.setFocus()
    field.selectAll()
    QTest.keyClicks(field, "10")
    QTest.keyClick(field, Qt.Key.Key_M)
    assert page.manual_columns.value() == 11
    QTest.keyClick(field, Qt.Key.Key_W)
    assert page.manual_columns.value() == 10


@pytest.mark.parametrize(
    "first,last,expected,verb",
    [
        (11, 53, 65, "Extend"),
        (81, 39, 27, "Extend"),
        (457, 509, 497, "Trim"),
        (53, 1, 13, "Trim"),
    ],
)
def test_exact_manual_geometry_requires_an_explicit_endpoint_decision(
    page, first, last, expected, verb
):
    # Odd addresses preserve the sample origin for either direction.
    select(page, first, last)
    before = bytes(page.doc.data)
    page.manual_columns.setValue(7)
    assert not page.create.isEnabled() and page.definition() is None
    assert page.bounds() == (min(first, last), max(first, last) + 2)
    assert "of 7 samples" in page.summary.text() and page.align_end.isVisible()
    assert page.align_end.text() == f"{verb} end to 0x{expected:X}"
    QTest.mouseClick(page.align_end, Qt.MouseButton.LeftButton)
    m = page.definition()
    assert page.offset(page.anchor) == first and page.offset(page.cursor) == expected
    assert (
        page.bounds()
        == (m.offset, m.end)
        == (min(first, expected), max(first, expected) + 2)
    )
    assert page.create.isEnabled() and m.cols == 7
    assert m.rows * m.cols * m.width == m.end - m.offset
    assert bytes(page.doc.data) == before and not page.doc.byte_revision


def test_no_complete_row_at_file_edge_and_explicit_auto(page):
    page.manual_columns.setValue(16)
    select(page, 505, 507)
    assert page.definition() is None and not page.align_end.isVisible()
    assert "reduce the column count" in page.summary.text()
    page.set_document(Document(bytes(256)))
    assert page.manual_columns.value() == 0
    select(page, 20, 66)
    choice = page.shapes.findText("6 × 4")
    assert choice >= 0
    page.shapes.setCurrentIndex(choice)
    page.nudge_columns(1)
    assert page.manual_columns.value() == 5 and not page.create.isEnabled()
    page.manual_columns.setValue(0)
    assert (page.definition().rows, page.definition().cols) == (6, 4)


def test_row_grid_keeps_phase_across_lanes_and_stays_pixel_bounded(page):
    every, guides = row_guides(500, 140, 7, 507, 800)
    assert every == 1 and list(guides) == list(range(500, 640, 7))
    every, guides = row_guides(700, 145, 7, 507, 800)
    assert every == 1 and guides[0] == 703
    every, guides = row_guides(137, 2_000_000, 1, 57, 640)
    assert (
        every > 1 and len(guides) <= 129 and all((v - 57) % every == 0 for v in guides)
    )
    page.set_window(0, 100)
    page.lanes.setCurrentText("2")
    old_graph = page.canvas.grab().toImage()
    page.manual_columns.setValue(7)
    assert old_graph != page.canvas.grab().toImage()
