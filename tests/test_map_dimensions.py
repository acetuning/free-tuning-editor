import os
from dataclasses import replace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QToolButton

from tunersbay.map_dimensions import MapDimensions, resize_definition
from tunersbay.maps import Axis, MapDef


def test_resize_preserves_addresses_encoding_and_explicit_stride():
    image = bytearray(range(128))
    before = bytes(image)
    m = MapDef("Pressure", 14, 2, 4, dtype="i16", endian="big", column_major=True,
               row_stride=8, factor=-1.2, bias=10, unit="mbar",
               x=Axis("rpm", "1/min", offset=92, stride=9, endian="big"),
               y=Axis("Y", "bar", values=(9, 14)))
    resized = resize_definition(m, len(image), cols=3, rows=1)
    assert resized == replace(m, rows=1, cols=3, y=replace(m.y, values=(9,)))
    assert resized.cell_offset(0, 2) == m.cell_offset(0, 2)
    assert resized.x.value(image, 2) == m.x.value(image, 2)
    assert image == before
    with pytest.raises(ValueError, match="fixed breakpoints"):
        resize_definition(m, len(image), cols=4, rows=3)
    with pytest.raises(ValueError, match="Axis at"):
        resize_definition(m, len(image), cols=5, rows=2)
    with pytest.raises(ValueError, match="Storage stride"):
        resize_definition(replace(m, y=Axis()), len(image), cols=4, rows=5)


def test_controls_keep_last_valid_preview_and_restore_fixed_labels():
    app = QApplication.instance() or QApplication([])
    m = MapDef("Example", 2, 3, 3, dtype="u8", x=Axis("Speed", "rpm", values=(700, 950, 2300)))
    w = MapDimensions(m, bytes(32))
    w.show()
    app.processEvents()
    definitions, validity = [], []
    w.definitionChanged.connect(definitions.append)
    w.validityChanged.connect(validity.append)
    buttons = {b.accessibleName(): b for b in w.findChildren(QToolButton)}
    QTest.mouseClick(buttons["Decrease columns"], Qt.MouseButton.LeftButton)
    assert w.definition.x.values == (700, 950)
    w.nudge(1, -1)
    assert w.definition.x == m.x and (w.definition.cols, w.definition.rows) == (3, 2)
    last = w.definition
    QTest.mouseClick(buttons["Increase columns"], Qt.MouseButton.LeftButton)
    assert not w.valid and w.definition == last and len(definitions) == 2
    assert "fixed breakpoints" in w.error
    w.cols.setValue(2)
    assert validity == [False, True] and definitions[-1] == w.definition
    w.rows.setValue(30)
    assert not w.valid and "beyond the image end" in w.error
    events = len(definitions), len(validity)
    w.set_initial(m)
    assert w.valid and w.definition == m and w.rows.value() == 3 and not w.error
    assert events == (len(definitions), len(validity))
    w.close()
