import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from tunersbay.document import Document
from tunersbay.hexview import HexView


@pytest.mark.parametrize("width,height", [(1920, 1080), (1280, 720)])
def test_hex_digits_fill_the_viewport_and_large_column_counts_scroll(width, height):
    app = QApplication.instance() or QApplication([])
    h = HexView()
    h.set_document(Document(bytes(131072)))
    h.resize(width, height)
    h.show()
    app.processEvents()
    t = h.table
    header = t.horizontalHeader()
    widths = [t.columnWidth(i) for i in range(12)]
    assert max(widths) - min(widths) <= 1
    assert (
        sum(widths) == t.viewport().width() and not t.horizontalScrollBar().isVisible()
    )
    assert t.font().pointSizeF() >= 12 and h.model.fixed == t.font()
    assert t.verticalHeader().defaultSectionSize() >= t.fontMetrics().height() + 8
    top, signal = h.splitter.sizes()
    assert 0.35 <= signal / (top + signal) <= 0.40
    h.bits.setCurrentIndex(2)
    h.numbers.setCurrentIndex(1)
    h.source.setCurrentText("Difference")
    h.col_count.setValue(48)
    app.processEvents()
    assert t.columnWidth(47) >= t.fontMetrics().horizontalAdvance("-4294967295") + 12
    assert header.length() > t.viewport().width()
    assert t.horizontalScrollBar().maximum() > 0 and t.horizontalScrollBar().isVisible()
    t.horizontalScrollBar().setValue(t.horizontalScrollBar().maximum())
    assert t.columnAt(t.viewport().width() - 1) == 47
    assert (
        h.model.headerData(47, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
        == "+BC"
    )
    h.close()
