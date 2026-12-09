import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from dataclasses import replace
from unittest.mock import patch

import pytest
from PySide6.QtWidgets import QApplication, QDialogButtonBox

from tunersbay import workbench as wb
from tunersbay.map_extent import ExtentDialog, adjacent_axes, extend_definition
from tunersbay.maps import Axis, MapDef


def test_four_edges_packed_row_and_padded_column_major():
    d = MapDef("Grid", 40, 3, 4, "u8", reciprocal=True, reciprocal_shift=2)
    result = extend_definition(d, 200, top=1, bottom=2, left=2, right=1)
    assert (result.rows, result.cols, result.offset, result.stride) == (6, 7, 31, 7)
    assert result.cell_offset(1, 2) == d.offset and result.reciprocal_shift == 2
    padded = replace(d, row_stride=8, column_major=True)
    updated = extend_definition(padded, 200, top=1, left=2, bottom=2)
    assert (
        updated.cell_offset(1, 2) == padded.offset and updated.stride == padded.stride
    )
    assert updated.cell_offset(2, 3) == padded.cell_offset(1, 1)
    with pytest.raises(ValueError, match="stride"):
        extend_definition(padded, 200, top=6)
    with pytest.raises(ValueError, match="outside"):
        extend_definition(d, 200, left=41)
    with pytest.raises(ValueError, match="beyond"):
        extend_definition(d, 58, bottom=2)


def test_recalculate_inline_axes_independent_offsets_and_fixed_labels():
    d = MapDef(
        "Field",
        16,
        2,
        3,
        "u8",
        x=Axis("x", "s", 13, "u8"),
        y=Axis("y", "deg", 9, "u16", factor=2, reciprocal=True),
    )
    assert adjacent_axes(d) == ("x", "y")
    plain = extend_definition(d, 100, bottom=1, right=1)
    assert (plain.x.offset, plain.y.offset) == (13, 9)
    adjusted = extend_definition(d, 100, bottom=1, right=1, recalculate_axes=True)
    assert (adjusted.x.offset, adjusted.y.offset) == (12, 6)
    assert adjusted.y.reciprocal
    explicit = extend_definition(d, 100, left=1, offset=55, x_offset=21, y_offset=72)
    assert (explicit.offset, explicit.x.offset, explicit.y.offset) == (55, 21, 72)
    f = replace(d, x=Axis("x", values=(1, 3, 7)), y=Axis())
    with pytest.raises(ValueError, match="fixed X"):
        extend_definition(f, 80, left=1)
    with pytest.raises(ValueError, match="original X"):
        extend_definition(f, 80, right=1, x_values=(1, 2, 7, 11))
    assert extend_definition(f, 80, left=1, x_values=(-1, 1, 3, 7)).x.values == (
        -1,
        1,
        3,
        7,
    )


def test_native_preview_and_workbench_history():
    _app = QApplication.instance() or QApplication([])
    w = wb.Workbench()
    try:
        original = w.maps[0]
        snapshot = bytes(w.doc.data)

        def approve(dialog):
            assert not dialog.buttons.button(
                QDialogButtonBox.StandardButton.Ok
            ).isEnabled()
            dialog.edges["right"].setValue(1)
            assert dialog.definition and "stride" in dialog.preview.text()
            dialog.buttons.button(QDialogButtonBox.StandardButton.Ok).click()
            return dialog.result()

        with patch.object(ExtentDialog, "exec", approve):
            w.extend_map_edges()
        assert w.maps[0].cols == original.cols + 1 and w.doc.data == snapshot
        w.doc.undo()
        assert w.maps[0] == original
        w.doc.redo()
        assert w.maps[0].cols == original.cols + 1
    finally:
        w.doc.mark_saved()
        w.close()
