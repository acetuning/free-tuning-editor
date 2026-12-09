"""Plot redraws and selection-header work remain bounded by the visible area."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PySide6.QtCore import QItemSelection, QItemSelectionModel, QPoint, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionHeader

from tunersbay.map_plot import MapPlot
from tunersbay.map_ui import MapTable, MapTableView
from tunersbay.maps import MapDef


def test_surface_reuses_plotted_pixels_until_view_or_values_change():
    app = QApplication.instance() or QApplication([])
    plot = MapPlot(surface=True)
    image = bytearray(range(25))
    plot.resize(640, 350)
    plot.set_map(MapDef("Plane", 0, 5, 5, dtype="u8"), image, None)
    with patch.object(plot, "_surface", wraps=plot._surface) as draw:
        plot.show()
        app.processEvents()
        before = plot.grab().toImage()
        plot.select_cell(4, 4)
        after = plot.grab().toImage()
        assert draw.call_count == 1 and before != after
        plot.angle += 30
        assert plot.grab().toImage() != after and draw.call_count == 2
        image[0] = 100
        plot.invalidate()
        plot.grab()
        assert draw.call_count == 3
    plot.close()


def test_large_map_highlights_visible_headers_without_visiting_whole_sections():
    app = QApplication.instance() or QApplication([])
    view = MapTableView()
    view.resize(540, 270)

    class CountFlags(MapTable):
        reads = 0

        def flags(self, index):
            self.reads += 1
            return super().flags(index)

    model = CountFlags(view)
    view.setModel(model)
    model.assign(
        MapDef("Test surface", 0, 300, 2400, dtype="u8"), bytes(300 * 2400), None
    )
    view.show()
    app.processEvents()
    model.reads = 0
    selected = QItemSelection(model.index(0, 0), model.index(299, 2399))
    view.selectionModel().select(
        selected, QItemSelectionModel.SelectionFlag.ClearAndSelect
    )
    app.processEvents()
    view.grab()
    assert model.reads < 2500
    for header in (view.horizontalHeader(), view.verticalHeader()):
        option = QStyleOptionHeader()
        header.initStyleOptionForIndex(option, 0)
        assert option.state & QStyle.StateFlag.State_On
        assert option.state & QStyle.StateFlag.State_Sunken
    view.clearSelection()
    header = view.horizontalHeader()
    QTest.mouseClick(
        header.viewport(),
        Qt.MouseButton.LeftButton,
        pos=QPoint(10, header.height() // 2),
    )
    ranges = view.selectionModel().selection()
    selection = ranges.first()
    assert (
        selection.left(),
        selection.right(),
        selection.top(),
        selection.bottom(),
    ) == (0, 0, 0, 299)
    view.close()
