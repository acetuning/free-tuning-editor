import math
import os
import struct

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from tunersbay.calibration import (
    Calibration,
    expression_calibration,
    formula_calibration,
    from_points,
)
from tunersbay.calibration_ui import CalibrationDialog
from tunersbay.document import Document, load_project, save_project
from tunersbay.formats import kp, winols
from tunersbay.map_properties import MapPropertiesDialog
from tunersbay.maps import Axis, MapDef
from tunersbay.workbench import Workbench


@pytest.fixture
def app():
    return QApplication.instance() or QApplication([])


def test_formula_templates_expression_and_inverse_round_trip():
    for coefficients in ([3, 2, -5, 4], [-1, 7, 2, 4]):
        forward = formula_calibration(coefficients)
        inverse = formula_calibration(coefficients, swap=True)
        for raw in (-100, 0, 42):
            assert forward.backward(forward.forward(raw)) == pytest.approx(raw)
            assert inverse.forward(forward.forward(raw)) == pytest.approx(raw)
    expected = Calibration(24, 5, True, 3)
    assert formula_calibration([48, 2, 6, 5], reciprocal=True) == expected
    assert expression_calibration("P1/(P2*input+P3)+P4", [48, 2, 6, 5]) == expected
    assert expression_calibration("(x+3)*10") == Calibration(10, 30)
    assert expression_calibration("100/(0.00001*x)").forward(2000) == 5000
    backward = expression_calibration("48/(2*x+6)+5", swap=True)
    for x in (-30, -2, 0, 42):
        assert backward.forward(expected.forward(x)) == pytest.approx(x)
        assert expected.backward(expected.forward(x)) == pytest.approx(x)
    for expr in (
        "x*x",
        "x/x",
        "1/(x-x)",
        "5",
        "__import__('os')",
        "P5*x",
        "(?",
        "x + 1e99999",
    ):
        with pytest.raises(ValueError):
            expression_calibration(expr)
    with pytest.raises(ValueError):
        formula_calibration([0, 5, 0, 0])


def test_two_and_three_reference_points():
    assert from_points([(0, 50), (20, -10)]) == Calibration(-3, 50)
    assert from_points([(1, 11), (3, 9), (5, 8)], True) == Calibration(24, 5, True, 3)
    with pytest.raises(ValueError, match="distinct"):
        from_points([(1, 2), (1, 5)])
    with pytest.raises(ValueError, match="straight line"):
        from_points([(0, 1), (3, 4), (7, 8)], True)


def test_stored_values_quantization_and_poles(tmp_path):
    d = MapDef(
        "Pressure",
        0,
        1,
        3,
        "i16",
        "big",
        24,
        5,
        reciprocal=True,
        reciprocal_shift=3,
        x=Axis(
            "Speed",
            "rpm",
            6,
            "u8",
            "little",
            48,
            2,
            reciprocal=True,
            reciprocal_shift=1,
        ),
    )
    doc = Document(struct.pack(">hhhBBB", 1, 3, -3, 1, 2, 3))
    d.validate(len(doc.data))
    assert d.value(doc.data, 0, 0) == 11 and d.x.value(doc.data, 1) == 18
    assert math.isnan(d.value(doc.data, 0, 2))
    with pytest.raises(ValueError, match="no finite"):
        d.encode(5)
    with pytest.raises(ValueError, match="pole"):
        d.encode(1000)
    assert d.encode(8) == b"\x00\x05"
    doc.write(0, d.encode(8))
    assert d.value(doc.data, 0, 0) == 8
    filename = tmp_path / "scale.tbproj"
    save_project(filename, doc, [d.to_dict()])
    reloaded, maps = load_project(filename)
    assert MapDef.from_dict(maps[0]) == d and d.value(reloaded.data, 0, 0) == 8
    legacy = d.to_dict()
    for entry in (legacy, legacy["x"], legacy["y"]):
        entry.pop("reciprocal")
        entry.pop("reciprocal_shift")
        entry.pop("scale_index", None)
    assert MapDef.from_dict(legacy).value(doc.original, 0, 0) == 29


def test_imported_kp_and_exported_winols_reciprocal_scaling():
    row = {
        "DataOrg": "eByte",
        "Columns": 2,
        "Rows": 1,
        "Fieldvalues.StartAddr": 0,
        "bReciprocal": 1,
        "Fieldvalues.Factor": 24,
        "Fieldvalues.PreOffset": 3,
        "Fieldvalues.Offset": 5,
        "AxisX.DataSrc": "eRom",
        "AxisX.DataAddr": 2,
        "AxisX.DataOrg": "eByte",
        "AxisX.bReciprocal": 1,
        "AxisX.Factor": 36,
        "AxisX.Offset": 1,
    }
    image = bytes([1, 3, 2, 4])
    m = winols.to_map(row, 0)
    assert m.value(image, 0, 1) == 9 and m.x.value(image, 0) == 19
    row["bOriginal"] = 1
    assert winols.to_map(row, 0).value(image, 0, 1) == 3
    k = {
        "id": "Surface",
        "rows": 1,
        "cols": 2,
        "address": "0x0",
        "data": {"bits": 8},
        "value": {"conversion": {"reciprocal": True, "factor": 24, "offset": 5}},
        "x": {
            "source": "image",
            "stored": "absolute",
            "address": "0x2",
            "data": {"bits": 8},
            "value": {"conversion": {"reciprocal": True, "factor": 36, "offset": 1}},
        },
    }
    m = kp.to_map(k, image, set())
    assert m.value(image, 0, 1) == 13 and m.x.value(image, 0) == 19


def test_native_calculator_from_workbench_properties_cancel_commit_and_undo(app):
    w = Workbench()
    before = w.maps[0]
    original = w.doc.original
    errors = []

    def visit(fn):
        def run():
            dialog = app.activeModalWidget()
            try:
                fn(dialog)
            except (
                AssertionError,
                ArithmeticError,
                ValueError,
                TypeError,
                AttributeError,
            ) as e:
                errors.append(e)
            finally:
                if dialog.isVisible():
                    dialog.reject()

        return run

    def props(d):
        assert isinstance(d, MapPropertiesDialog)
        d.tabs.setCurrentWidget(d.x)

        def cancel(calc):
            assert isinstance(calc, CalibrationDialog)
            calc.mode.setCurrentIndex(1)
            calc.inverse[0].setText("400")
            assert d._read().x.reciprocal
            calc.reject()

        QTimer.singleShot(0, visit(cancel))
        d.x.calculate_button.click()
        assert d._read().x == before.x

        def axis_calc(calc):
            calc.mode.setCurrentIndex(4)
            assert [v for _, v in calc.samples][:2] == [40, 365]
            calc.corners[0][2].setText("100")
            calc.corners[1][2].setText("750")
            assert calc.calibration == Calibration(2, 20)
            calc.test_physical.setText("230")
            calc.try_value(1)
            assert calc.test_raw.text() == "105"
            calc.buttons.button(QDialogButtonBox.StandardButton.Ok).click()

        QTimer.singleShot(0, visit(axis_calc))
        d.x.calculate_button.click()
        d.tabs.setCurrentWidget(d.y)

        def other_axis(calc):
            calc.mode.setCurrentIndex(3)
            calc.three.setChecked(True)
            for (raw, shown), (x, y) in zip(calc.pairs, [(1, 11), (3, 9), (5, 8)]):
                raw.setText(str(x))
                shown.setText(str(y))
            assert calc.calibration == Calibration(24, 5, True, 3)
            calc.accept()

        QTimer.singleShot(0, visit(other_axis))
        d.y.calculate_button.click()
        d.tabs.setCurrentIndex(0)

        def value_calc(calc):
            calc.mode.setCurrentIndex(2)
            calc.expression.setCurrentText("48/(2*x+6)+5")
            assert calc.calibration == Calibration(24, 5, True, 3)
            calc.accept()

        QTimer.singleShot(0, visit(value_calc))
        d.calculate_button.click()
        d.accept()

    QTimer.singleShot(0, visit(props))
    try:
        w.edit_map()
        assert not errors, errors
        m = w.maps[0]
        assert m.x.value(w.doc.data, 0) == 100 and m.x.value(w.doc.data, 13) == 750
        assert m.y.reciprocal and m.value(w.doc.data, 0, 0) == pytest.approx(
            5 + 24 / 903
        )
        assert (
            w.doc.data == original
            and w.editor.model.headerData(
                0, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole
            )
            == "100"
        )
        assert (
            not w.editor.surface.grab().isNull() and not w.editor.curve.grab().isNull()
        )
        assert w.doc.undo() and w.maps[0] == before
        assert w.doc.redo() and w.maps[0] == m
    finally:
        w.doc.mark_saved()
        w.close()


def test_axis_source_modes_and_corners_read_real_storage(app, monkeypatch):
    # A column-major 2×3 table, padded between columns. X and Y have unrelated strides.
    data = bytearray(160)
    d = MapDef(
        "Corners",
        16,
        2,
        3,
        dtype="u8",
        column_major=True,
        row_stride=5,
        x=Axis("X", offset=65, dtype="u16", endian="big", stride=5),
        y=Axis(values=(2, 6)),
    )
    for r in range(2):
        for c in range(3):
            data[d.cell_offset(r, c)] = 40 + r * 3 + c
    for i, x in enumerate((55, 773, 1200)):
        struct.pack_into(">H", data, 65 + 5 * i, x)
    form = MapPropertiesDialog(d, data)
    assert [v for _, v in form._source_samples(form)][:4] == [40, 45, 42, 43]
    assert [v for _, v in form._source_samples(form.x)] == [55, 1200, 773]
    assert [v for _, v in form._source_samples(form.y)] == [2, 6]

    def offset(dialog):
        dialog.mode.setCurrentIndex(0)
        dialog.linear[1].setText("3")
        dialog.linear[2].setText("10")
        return 1

    monkeypatch.setattr(CalibrationDialog, "exec", offset)
    form.y.calculate_button.click()
    assert form._read().y.values == (16, 28)
    form.x.mode.setCurrentText("Cell index")
    form.x.calculate_button.click()
    changed = form._read()
    assert changed.x.scale_index and changed.x.value(data, 2) == 16
    assert MapDef.from_dict(changed.to_dict()).x.value(data, 2) == 16
    assert Axis(factor=3, bias=10).value(data, 2) == 2
    form.x.mode.setCurrentText("From file")
    form.x.reciprocal.setChecked(True)
    form.x.shift.setText("-55")
    changed = form._read()
    assert math.isnan(changed.x.value(data, 0))
    assert not form.plot.grab().isNull()


def test_calculator_shows_poles_and_refuses_insufficient_corners(app):
    d = CalibrationDialog(
        "Scalar", Calibration(24, 5, True, 3), [("Cell", 1)], lambda _: None
    )
    d.test_raw.setText("-3")
    d.try_value(0)
    assert not d.test_physical.text() and "zero" in d.error.text()
    d.test_physical.setText("5")
    d.try_value(1)
    assert not d.test_raw.text() and "finite" in d.error.text()
    d.mode.setCurrentIndex(4)
    d.corners[0][2].setText("20")
    d.corners[1][2].setText("30")
    assert not d.buttons.button(QDialogButtonBox.StandardButton.Ok).isEnabled()
