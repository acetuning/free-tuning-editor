import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from tunersbay.detection import Candidate
from tunersbay.document import Document
from tunersbay.maps import Axis, MapDef
from tunersbay.similar_maps import similar_maps
from tunersbay.workbench import Workbench


def test_search_checks_all_cells_strides_axes_and_storage_orders():
    image = bytearray(256)
    src = MapDef(
        "Source", 0, 3, 5, "u8", row_stride=8, x=Axis(offset=128), y=Axis(offset=144)
    )
    identical = replace(
        src, offset=40, column_major=True, row_stride=4, name="Same values"
    )
    variant = replace(src, offset=80, x=Axis(offset=196), name="Variant")
    for d in (src, identical, variant):
        for r in range(3):
            for c in range(5):
                image[d.cell_offset(r, c)] = (r * 5 + c) * 10
    image[variant.cell_offset(1, 2)] += 7
    assert similar_maps(src, [src, variant, identical, identical], image, 5) == [
        (identical, 0),
        (variant, 5),
    ]
    assert similar_maps(src, [variant, identical], image, 4.99) == [(identical, 0)]
    assert similar_maps(src, [variant, identical], image, 8, match_axes=True) == [
        (identical, 0)
    ]
    assert similar_maps(src, [replace(identical, rows=2)], image, 100) == []


def test_potential_navigation_wraps_in_both_views_and_filters_evidence():
    app = QApplication.instance() or QApplication([])
    w = Workbench()
    try:
        # Keep this deterministic even if the opening workshop scan finishes mid-test.
        w.search_number += 1
        doc = Document(bytes(3000))
        w.set_document(doc, ())
        w.search_number += 1
        d1, d2 = MapDef("First", 120, 2, 4, "u8"), MapDef("Second", 421, 2, 4, "u8")
        w.hits = (
            Candidate(d1, 0.83, "Shared axes"),
            Candidate(d2, 0.99, "Shared axes"),
        )
        w._display_candidates()
        w.tabs.setCurrentWidget(w.hex)
        w.hex.goto(0)
        w.go_potential(1)
        assert w.hex.selected_offset() == d1.offset
        w.go_potential(-1)
        assert w.hex.selected_offset() == d2.offset
        w.show_waveform(d1)
        w.go_potential(-1)
        assert w.hex.wave_page.template == d2
        w.go_potential(1)
        assert w.hex.wave_page.template == d1
        w.gallery.query.setText("axes 2 x 4 u8")
        w.gallery.min_score.setCurrentIndex(w.gallery.min_score.findData(0.85))
        assert w.gallery.current_definition() == d2
        assert w.gallery.model.rowCount() == 1
        w.review_similar([])
        assert "No maps" in w.statusBar().currentMessage()
        app.processEvents()
    finally:
        w.close()


def test_import_picker_accepts_multiple_csvs_against_original(tmp_path):
    app = QApplication.instance() or QApplication([])
    paths = []
    for i, offset in enumerate((16, 96)):
        path = tmp_path / f"maps-{i}.csv"
        path.write_text(f"Address;Name;Size\n{offset};Test {i};3x2\n")
        paths.append(str(path))
    w = Workbench()
    seen = []
    try:
        with (
            patch(
                "tunersbay.workbench.QFileDialog.getOpenFileNames",
                return_value=(paths, ""),
            ),
            patch("tunersbay.workbench.form_dialog", return_value=True),
            patch.object(
                w, "run_task", side_effect=lambda text, job, done: done(job())
            ),
            patch.object(
                w, "pick", side_effect=lambda title, maps, **kw: seen.extend(maps)
            ),
        ):
            w.import_defs()
        assert [(d.offset, d.rows, d.cols) for d in seen] == [(16, 2, 3), (96, 2, 3)]
    finally:
        w.close()
        app.processEvents()
