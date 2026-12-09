"""Exercise native selection, real binary thumbnails and virtualized painting."""

import os
from time import monotonic

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import struct
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from tunersbay import candidate_gallery as cg
from tunersbay.detection import Candidate
from tunersbay.maps import Axis, MapDef


@pytest.fixture
def gallery():
    app = QApplication.instance() or QApplication([])
    image = bytearray(range(256)) * 1024
    widget = cg.CandidateGallery(image)
    widget.resize(1020, 605)
    widget.show()
    app.processEvents()
    yield widget, app
    widget.close()


def candidates(count):
    return [
        Candidate(
            MapDef(
                f"Candidate {i}", 128 * i, rows=4 if i % 2 else 1, cols=8, dtype="u8"
            ),
            0.8,
            "Matching breakpoints",
        )
        for i in range(count)
    ]


def test_scan_states_filter_and_accept_current_or_checked(gallery):
    g, app = gallery
    assert g.pages.currentWidget() is g.empty and not g.add.isEnabled()
    rows = candidates(6)
    g.set_candidates(rows)
    app.processEvents()
    assert g.pages.currentWidget() is g.split
    assert g.name.text() == rows[0].definition.name
    added = []
    g.addRequested.connect(lambda: added.append(g.selected_definitions()))
    g.add.click()
    assert added == [[rows[0].definition]]
    check = (
        g.list.itemDelegate().check_rect(g.list.visualRect(g.model.index(0))).center()
    )
    QTest.mouseClick(g.list.viewport(), Qt.MouseButton.LeftButton, pos=check)
    assert g.model.checked == {cg.geometry(rows[0].definition)}
    g.shapes.setCurrentIndex(g.shapes.findData("Surfaces"))
    assert g.model.rowCount() == 3
    g.check_shown.click()
    g.add.click()
    assert added[-1] == [rows[i].definition for i in (0, 1, 3, 5)]
    g.clear.click()
    assert not g.model.checked
    g.query.setText("4 × 8")
    assert g.model.rowCount() == 3
    g.query.setText("not found")
    assert g.pages.currentWidget() is g.empty and "No matching" in g.empty.text()
    g.set_image(bytearray(8192))
    assert not g.query.text() and not g.model.rowCount()
    g.set_error("decoder disconnected")
    assert g.empty.text() == "decoder disconnected"


def test_reuses_project_metadata_and_refreshes_table_and_chart(gallery):
    g, app = gallery
    image = bytearray(
        (Path(__file__).resolve().parents[1] / "examples/Workshop.bin").read_bytes()
    )
    g.set_image(image)
    d = MapDef("0x82", 130, 11, 14, dtype="u16", x=Axis(offset=102), y=Axis(offset=80))
    row = Candidate(d, 0.95, "Reference pattern")
    saved = replace(d, name="Load response", factor=0.1, unit="a.u.")
    g.set_candidates([row])
    g.set_existing([saved])
    assert g.current_definition() is saved and not g.selected_definitions()
    assert g.name.text() == "Load response" and "a.u." in g.meta.text()
    first = g.table_model.index(0, 0)
    assert first.data() == "90"
    app.processEvents()
    previous = g.model.chart(saved).toImage()
    located, opened = [], []
    g.locateRequested.connect(located.append)
    g.openRequested.connect(opened.append)
    g.locate.click()
    g.open_map.click()
    assert located == opened == [saved]
    struct.pack_into("<H", image, 130, 60000)
    g.refresh_image()
    app.processEvents()
    assert g.table_model.index(0, 0).data() == "6000"
    assert previous != g.model.chart(saved).toImage()
    assert g.plot.definition is saved


def wait_for_tile(check):
    until = monotonic() + 1.5
    while not check() and monotonic() < until:
        QTest.qWait(5)
    assert check()


def test_only_visible_thumbnails_are_rendered_and_scroll_to_distant_map(gallery):
    g, app = gallery
    rows = candidates(850)
    with patch.object(cg, "thumbnail", wraps=cg.thumbnail) as draw:
        g.set_candidates(rows)
        app.processEvents()
        g.grab()
        wait_for_tile(lambda: bool(g.model.cache))
        assert 0 < draw.call_count < 60
        target = g.model.index(824)
        g.list.setCurrentIndex(target)
        g.list.scrollTo(target)
        app.processEvents()
        g.grab()
        assert g.current_definition() == rows[824].definition
        wait_for_tile(lambda: cg.geometry(rows[824].definition) in g.model.cache)
        assert draw.call_count < 100
    assert len(g.model.cache) <= 160


def test_embedded_definition_with_no_score_can_be_previewed_and_added(gallery):
    g, app = gallery
    defined = Candidate(
        MapDef("Original curve", 16, cols=8, dtype="u8"), None, "OLS definition"
    )
    g.set_candidates([defined])
    app.processEvents()
    assert not g.grab().isNull()
    assert g.selected_definitions() == [defined.definition] and g.add.isEnabled()
    assert "OLS definition" in g.reason.text()


def test_adding_and_replacing_preserve_geometry_filter_checks_and_scroll(gallery):
    g, app = gallery
    rows = candidates(850)
    g.set_candidates(rows)
    g.shapes.setCurrentIndex(g.shapes.findData("Surfaces"))
    g.query.setText("Candidate")
    app.processEvents()
    active = g.model.index(307)
    target = rows[615].definition
    saved = replace(target, name="Known Candidate")
    g.list.setCurrentIndex(active)
    g.list.scrollTo(active)
    app.processEvents()
    g.model.setData(active, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    g.model.setData(
        g.model.index(306), Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole
    )
    current, anchor, top = g._view_state()
    assert current == cg.geometry(target) and anchor is not None
    g.set_existing([saved])
    assert g.current_definition() is saved
    g.set_candidates(rows[2:] + rows[:2])
    app.processEvents()
    assert g.query.text() == "Candidate" and g.shapes.currentData() == "Surfaces"
    assert g.current_definition() is saved and g.selected_definitions() == [
        rows[613].definition
    ]
    current_after, anchor_after, top_after = g._view_state()
    assert current == current_after and top == top_after
    # The anchor's previous column may shift when the list is reordered.
    assert abs(anchor_after[0] - anchor[0]) <= 4 * 128
