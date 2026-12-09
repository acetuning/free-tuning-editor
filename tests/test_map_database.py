import os
from time import perf_counter

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from threading import Event
from unittest.mock import patch

import pytest
from PySide6.QtCore import QEventLoop, QSettings, QStandardPaths, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QFileDialog

from tunersbay import map_database as storage
from tunersbay import workbench as wb
from tunersbay.detection import Candidate
from tunersbay.map_database import MapDatabase, recognize_saved
from tunersbay.map_database_ui import MapDatabaseDialog
from tunersbay.maps import Axis, MapDef


def wait_for_jobs(window):
    loop = QEventLoop()
    ticks = []
    start = perf_counter()
    timer = QTimer()
    timer.setInterval(10)

    def tick():
        ticks.append(perf_counter() - start)
        if not window.jobs or ticks[-1] > 45:
            loop.quit()

    timer.timeout.connect(tick)
    timer.start()
    loop.exec()
    timer.stop()
    assert not window.jobs
    return ticks


def reference():
    image = bytearray([0] * 120)
    image[20:23], image[25:28] = b"abc", b"XYZ"
    image[3:6], image[51:53] = b"uvw", b"jk"
    d = MapDef(
        "Three by two",
        20,
        rows=2,
        cols=3,
        dtype="u8",
        row_stride=5,
        reciprocal=True,
        factor=300,
        bias=-5,
        unit="unit",
        x=Axis("Speed", "rpm", 3, "u8", factor=2),
        y=Axis("Load", "%", 51, "u8"),
        description="Workshop",
    )
    return bytes(image), d


def test_persistence_update_and_independent_relocation(tmp_path):
    image, d = reference()
    path = tmp_path / "maps.sqlite"
    db = MapDatabase(path)
    db.save(d, image, "Source.bin")
    db.save(replace(d, name="Corrected"), image, "Source.bin")
    db = MapDatabase(path)
    (entry,) = db.entries()
    updated = replace(d, name="Corrected")
    assert db.locate(entry, image) == updated
    # Actual cell bytes and independently re-positioned axes match; table padding changed.
    target = bytearray(160)
    target[40:43], target[45:48] = b"abc", b"XYZ"
    target[43:45], target[90:93], target[124:126] = b"QQ", b"uvw", b"jk"
    located = replace(
        updated, offset=40, x=replace(d.x, offset=90), y=replace(d.y, offset=124)
    )
    assert db.locate(entry, target) == located
    hits = [
        Candidate(MapDef("Unknown", 40, 2, 3, "u8"), 0.8, "Structural"),
        Candidate(MapDef("Other", 44, 2, 3, "u8"), 0.6, "Structural"),
    ]
    recognized = recognize_saved(hits, target, path)
    assert recognized[0].definition == located and recognized[0].score == 0.8
    assert recognized[1] == hits[1]
    assert recognize_saved(hits, target, tmp_path / "absent") == hits


def test_ambiguous_moved_map_and_repeated_axis(tmp_path):
    image = bytearray(100)
    image[5:7] = image[11:13] = b"xy"
    image[15:17] = b"pq"
    m = MapDef("Pair", 15, 1, 2, "u8", x=Axis("X", offset=11, dtype="u8"))
    db = MapDatabase(tmp_path / "db")
    db.save(m, image, "relative.bin")
    (entry,) = db.entries()
    target = b"padding" + image
    assert db.locate(entry, target) == replace(m, offset=22, x=replace(m.x, offset=18))
    with pytest.raises(ValueError, match="no unique exact match"):
        db.locate(entry, target + image)


def test_conflicting_names_only_auto_use_direct_reference(tmp_path):
    image, d = reference()
    db = MapDatabase(tmp_path / "db")
    db.save(d, image, "First.bin")
    other = b"extra" + image
    db.save(
        replace(
            d,
            name="Other",
            offset=25,
            x=replace(d.x, offset=8),
            y=replace(d.y, offset=56),
        ),
        other,
        "Second.bin",
    )
    hit = Candidate(MapDef("?", 20, 2, 3, "u8"), 0.5, "shape")
    assert recognize_saved([hit], image, db.path)[0].definition == d
    assert recognize_saved([hit], image + b"different", db.path) == [hit]


def test_database_dialog_search_and_apply_with_undo(tmp_path):
    _app = QApplication.instance() or QApplication([])
    w = wb.Workbench()
    try:
        d = w.maps[0]
        saved = replace(d, name="Definition from database")
        db = MapDatabase(tmp_path / "db")
        dlg = MapDatabaseDialog(w, db, w.doc.original, "Source.bin", [saved], saved)
        dlg.save_button.click()
        wait_for_jobs(w)
        dlg.search.setText("absent")
        assert not dlg.use_button.isEnabled()
        dlg.search.setText("from database")
        assert dlg.use_button.isEnabled()
        dlg.use_button.click()
        wait_for_jobs(w)
        assert (
            dlg.result() == QDialog.DialogCode.Accepted
            and dlg.result_definition == saved
        )

        def choose(dialog):
            dialog.use_button.click()
            wait_for_jobs(w)
            return dialog.result()

        with (
            patch.object(wb, "database_path", return_value=db.path),
            patch.object(MapDatabaseDialog, "exec", choose),
        ):
            w.map_database()
        assert w.maps[0] == saved and w.doc.data == w.doc.original
        w.doc.undo()
        assert w.maps[0] == d
        w.doc.redo()
        assert w.maps[0] == saved
    finally:
        w.doc.mark_saved()
        w.close()


def test_native_scan_and_manual_selection_apply_saved_properties(tmp_path):
    _app = QApplication.instance() or QApplication([])
    window = wb.Workbench()
    try:
        doc, definitions = wb.workshop()
        named = replace(definitions[0], name="Verified workshop scale")
        db = MapDatabase(tmp_path / "stored.sqlite")
        db.save(named, doc.original, doc.name)
        with patch.object(wb, "database_path", return_value=db.path):
            window.set_document(doc, [])
            wait_for_jobs(window)
            assert any(
                hit.definition == named and "Local map database" in hit.reason
                for hit in window.hits
            )
            window.tabs.setCurrentWidget(window.hex)
            window.hex.bits.setCurrentIndex(1)
            geometry = (named.offset, named.rows, named.cols, named.row_stride)
            with (
                patch.object(window.hex, "selection_geometry", return_value=geometry),
                patch.object(
                    wb.MapPropertiesDialog,
                    "exec",
                    return_value=QDialog.DialogCode.Accepted,
                ),
            ):
                window.create_map()
                wait_for_jobs(window)
            assert window.maps == (named,)
    finally:
        window.doc.mark_saved()
        window.close()


def test_switch_database_during_scan_and_during_old_label_job(tmp_path, monkeypatch):
    _app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(
        storage,
        "QSettings",
        lambda: QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat),
    )
    default = QStandardPaths.writableLocation(
        QStandardPaths.StandardLocation.AppLocalDataLocation
    )
    assert storage.database_path().parent == storage.Path(default)
    doc, maps = wb.workshop()
    a, b = tmp_path / "A", tmp_path / "B"
    for folder in (a, b):
        db = MapDatabase(folder / storage.DATABASE_FILENAME)
        db.save(replace(maps[0], name=folder.name), doc.original, doc.name)
    storage.set_database_folder(a)
    entered, release = Event(), Event()
    raw = [Candidate(replace(maps[0], name="Raw"), 0.92, "Detected")]
    calls = []

    def detector(*args, **kwargs):
        calls.append(True)
        entered.set()
        assert release.wait(5)
        return raw

    monkeypatch.setattr(wb, "detect_maps", detector)
    window = wb.Workbench()

    def switch(folder):
        def choose(dialog):
            dialog.folder_button.click()
            assert dialog.path_display.text() == str(folder / storage.DATABASE_FILENAME)
            dialog.reject()
            return dialog.result()

        with (
            patch.object(QFileDialog, "getExistingDirectory", return_value=str(folder)),
            patch.object(MapDatabaseDialog, "exec", choose),
        ):
            window.map_database()
        assert storage.database_path() == folder / storage.DATABASE_FILENAME

    try:
        assert entered.wait(2)
        switch(b)
        release.set()
        wait_for_jobs(window)
        assert window.hits[0].definition.name == "B" and len(calls) == 1
        # A late result from an earlier folder must not replace the new names.
        applying, resume = Event(), Event()

        def blocked(hits, image, path):
            if path.parent == a:
                applying.set()
                assert resume.wait(5)
            return recognize_saved(hits, image, path)

        with patch.object(wb, "recognize_saved", blocked):
            switch(a)
            assert applying.wait(2)
            switch(b)
            resume.set()
            wait_for_jobs(window)
        assert window.hits[0].definition.name == "B" and len(calls) == 1
        fresh = tmp_path / "new"
        switch(fresh)
        wait_for_jobs(window)
        assert window.hits == raw
        assert MapDatabase(fresh / storage.DATABASE_FILENAME).entries() == []
        assert (
            MapDatabase(a / storage.DATABASE_FILENAME).entries()[0].definition.name
            == "A"
        )
        assert (
            MapDatabase(b / storage.DATABASE_FILENAME).entries()[0].definition.name
            == "B"
        )
        assert QSettings(
            str(tmp_path / "settings.ini"), QSettings.Format.IniFormat
        ).value(storage.DATABASE_FOLDER_KEY) == str(fresh)
    finally:
        release.set()
        window.doc.mark_saved()
        window.close()


def test_slow_strided_signatures_leave_the_window_responsive(tmp_path):
    _app = QApplication.instance() or QApplication([])
    window = wb.Workbench()
    try:
        # A rare second data row is surrounded by millions of one-byte anchor hits.
        raw = bytearray(2 * 1024 * 1024)
        raw[-61] = 77
        original = bytes(raw)
        d = MapDef("Strided", len(raw) - 64, 8, 1, "u8", row_stride=3)
        db = MapDatabase(tmp_path / "large")
        dialog = MapDatabaseDialog(window, db, original, "Large.bin", [d], d)
        start = perf_counter()
        dialog.save_button.click()
        dispatch = perf_counter() - start
        assert dialog.busy and window.jobs
        saved = wait_for_jobs(window)
        assert dialog.selected() and saved[-1] / len(saved) < 0.2
        moved = MapDatabaseDialog(window, db, b"XYZ" + original, "Moved.bin")
        moved.use_button.click()
        assert moved.busy and window.jobs
        located = wait_for_jobs(window)
        assert moved.result_definition.offset == d.offset + 3
        assert located[-1] / len(located) < 0.2
        closed = MapDatabaseDialog(window, db, b"XYZ" + original, "Moved.bin")
        closed.use_button.click()
        closed.reject()
        wait_for_jobs(window)
        assert closed.result_definition is None
        print(
            f"2 MiB strided save dispatched in {dispatch:.3f}s; save {saved[-1]:.2f}s "
            f"with {len(saved)} ticks, locate {located[-1]:.2f}s with {len(located)} ticks"
        )
    finally:
        window.doc.mark_saved()
        window.close()
