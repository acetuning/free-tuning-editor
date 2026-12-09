"""Virtual hex table and viewport waveform. All offsets are zero-based file offsets."""

from itertools import islice

from PySide6.QtCore import (
    QAbstractTableModel,
    QEvent,
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPointF,
    QRect,
    QRectF,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QFontDatabase, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QComboBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyleOptionHeader,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from .file_waveform import FileWaveform, maps_at_pixel
from .hex_table import HexTable
from .plot_colors import (
    AREA,
    BG,
    EDITED,
    GRID,
    INK,
    MAP,
    MAP_MARKERS,
    MUTED,
    ORIGINAL,
    OUTSIDE_AREA,
    SELECTION,
    TRACE,
)

_NONZERO = bytes([0] + [1] * 255)


class HexModel(QAbstractTableModel):
    writeRequested = Signal(int, bytes)

    def __init__(self):
        super().__init__()
        self.doc = None
        self.width = 2
        self.endian = "little"
        self.columns = 12
        self.radix = 16
        self.source = "Working"
        self.first = 0
        self.first_row = 0
        self.window_rows = 96
        self.fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont)

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else min(self.window_rows, self.file_rows())

    def file_rows(self):
        if self.doc is None:
            return 0
        row_bytes = self.width * self.columns
        return (len(self.doc.data) - self.first + row_bytes - 1) // row_bytes

    @property
    def visible_first(self):
        return self.first + self.first_row * self.columns * self.width

    def shift_window(self, first_row):
        self.beginResetModel()
        self.first_row = first_row
        self.endResetModel()

    def columnCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else self.columns

    def offset(self, index):
        return (
            self.visible_first
            + (index.row() * self.columns + index.column()) * self.width
        )

    def headerData(self, section, orientation, role):
        if role == Qt.ItemDataRole.DisplayRole:
            if orientation == Qt.Orientation.Vertical:
                first = self.visible_first + section * self.width * self.columns
                return f" {first:08X} " if first >= 0 else "    —    "
            return f"+{section * self.width:02X}"
        return None

    def data(self, index, role):
        if not index.isValid() or self.doc is None:
            return None
        offset = self.offset(index)
        if offset < 0:
            return None
        edited = self.doc.data[offset : offset + self.width]
        original = self.doc.original[offset : offset + self.width]
        raw = original if self.source == "Original" else edited
        if not raw:
            return None
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            if len(raw) != self.width:
                return (
                    raw.hex(" ").upper()
                    if role == Qt.ItemDataRole.DisplayRole
                    else None
                )
            value = int.from_bytes(raw, self.endian)
            if self.source == "Difference":
                return f"{value - int.from_bytes(original, self.endian):+d}"
            return f"{value:0{self.width * 2}X}" if self.radix == 16 else str(value)
        if role == Qt.ItemDataRole.FontRole:
            return self.fixed
        if role == Qt.ItemDataRole.TextAlignmentRole:
            return Qt.AlignmentFlag.AlignCenter
        if role == Qt.ItemDataRole.ForegroundRole and edited != original:
            return EDITED
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"File offset 0x{offset:X}   ·   Bytes {raw.hex(' ').upper()}"
        return None

    def flags(self, index):
        if (
            not index.isValid()
            or not self.doc
            or not 0 <= self.offset(index) < len(self.doc.data)
        ):
            return Qt.ItemFlag.NoItemFlags
        flags = super().flags(index)
        if self.source == "Working" and self.offset(index) + self.width <= len(
            self.doc.data
        ):
            flags |= Qt.ItemFlag.ItemIsEditable
        return flags

    def setData(self, index, value, role):
        if (
            role != Qt.ItemDataRole.EditRole
            or not self.flags(index) & Qt.ItemFlag.ItemIsEditable
        ):
            return False
        try:
            raw = int(str(value).strip(), self.radix).to_bytes(self.width, self.endian)
        except (ValueError, OverflowError):
            return False
        self.writeRequested.emit(self.offset(index), raw)
        return True

    def configure(self, doc, width, endian, columns, radix, anchor):
        self.beginResetModel()
        self.doc, self.width, self.endian = doc, width, endian
        self.columns, self.radix = columns, radix
        # A partial leading row keeps all aligned words before the chosen origin accessible.
        self.first = -((-anchor) % (width * columns))
        self.first_row = 0
        self.endResetModel()


class HexColumnHeader(QHeaderView):
    """Style selected columns from the rectangular selection, independent of file size."""

    def __init__(self, table):
        super().__init__(Qt.Orientation.Horizontal, table)
        self.table = table

    def initStyleOptionForIndex(self, option, section):
        super().initStyleOptionForIndex(option, section)
        selection = self.table.selectionModel()
        model = self.table.model()
        if selection is None or model.doc is None:
            return
        selected = self.table.global_selection()
        stride = model.width * model.columns

        def coverage(column):
            if not 0 <= column < model.columns:
                return False, False
            first_offset = model.first + column * model.width
            first = (max(0, -first_offset) + stride - 1) // stride
            last = (len(model.doc.data) - 1 - first_offset) // stride
            if last < first:
                return False, False
            if selected:
                top, left, bottom, right = selected
                if left <= column <= right and top <= last and bottom >= first:
                    return True, top <= first and last <= bottom
            return False, False

        intersects, whole = coverage(section)
        if intersects:
            option.state |= QStyle.StateFlag.State_On
        if whole:
            option.state |= QStyle.StateFlag.State_Sunken
        visual = self.visualIndex(section)
        previous = coverage(self.logicalIndex(visual - 1))[1] if visual > 0 else False
        following = (
            coverage(self.logicalIndex(visual + 1))[1]
            if visual + 1 < self.count()
            else False
        )
        positions = QStyleOptionHeader.SelectedPosition
        if previous:
            option.selectedPosition = (
                positions.NextAndPreviousAreSelected
                if following
                else positions.PreviousIsSelected
            )
        elif following:
            option.selectedPosition = positions.NextIsSelected


class Waveform(QWidget):
    """Plots each sample in the visible hexdump rows, aligned to row boundaries."""

    addressPicked = Signal(int)

    def __init__(self, view):
        super().__init__()
        self.view = view
        self.start = self.count = 0
        self.map_labels = []
        self._map_press = None
        self.setMinimumHeight(98)
        self.setToolTip(
            "Click a marked map to open it, or a sample to select its address in the table."
        )

    def plot_box(self):
        return QRectF(9, 42, max(1, self.width() - 18), max(1, self.height() - 54))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BG)
        self.map_labels.clear()
        model = self.view.model
        if not model.doc:
            return
        table = self.view.table
        row = max(0, table.rowAt(0))
        last = table.rowAt(table.viewport().height() - 1)
        if last == -1:
            last = min(
                model.rowCount() - 1,
                row
                + table.height() // max(1, table.verticalHeader().defaultSectionSize()),
            )
        row_start = model.visible_first + row * model.columns * model.width
        self.start = max(row_start, row_start % model.width)
        self.count = min(
            (last - row + 1) * model.columns - (self.start - row_start) // model.width,
            (len(model.doc.data) - self.start) // model.width,
        )
        if self.count < 1:
            return
        box = self.plot_box()
        self.paint_candidates(painter, box)

        def values(data):
            return [
                int.from_bytes(data[i : i + model.width], model.endian)
                for i in range(
                    self.start, self.start + self.count * model.width, model.width
                )
            ]

        series = values(model.doc.data)
        original = values(model.doc.original)
        lo, hi = min(min(series), min(original)), max(max(series), max(original))

        def x(i):
            return box.left() + box.width() * i / max(1, self.count - 1)

        painter.setPen(GRID)
        first_grid = ((row_start - self.start) // model.width) % model.columns
        for i in range(first_grid, self.count, model.columns):
            painter.drawLine(QPointF(x(i), box.top()), QPointF(x(i), box.bottom()))
        for points, color in [(original, ORIGINAL), (series, TRACE)]:
            path = QPainterPath()
            for i, val in enumerate(points):
                point = QPointF(
                    x(i), box.bottom() - box.height() * (val - lo) / max(1, hi - lo)
                )
                if i == 0:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
            painter.setPen(QPen(color, 1.15))
            painter.drawPath(path)
        painter.setPen(MUTED)
        painter.drawText(10, 15, f"Signal   ·   0x{self.start:08X}   ·   {lo} … {hi}")

    def paint_candidates(self, painter, box):
        step = self.view.model.width
        end = self.start + self.count * step
        label_end = -1
        for m in self.view.wave_page.candidates_in(self.start, end):
            # The rightmost sample lies at the right edge of the graph. Use
            # fractional sample positions for byte-unaligned map boundaries.
            unit = box.width() / max(1, (self.count - 1) * step)
            left = min(box.right(), box.left() + max(0, m.offset - self.start) * unit)
            right = min(box.right(), box.left() + (m.end - self.start) * unit)
            span = max(1.0, right - left)
            color = MAP_MARKERS[(m.offset // step + m.rows + m.cols) % len(MAP_MARKERS)]
            tint = QColor(color)
            tint.setAlpha(21)
            painter.fillRect(QRectF(left, box.top(), span, box.height()), tint)
            painter.fillRect(QRectF(left, box.top() - 3, span, 3), color)
            painter.setPen(QPen(color, 1, Qt.PenStyle.DashLine))
            for bound, x in ((m.offset, left), (m.end, right)):
                if self.start <= bound <= end:
                    painter.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
            if span >= 52 and left >= label_end:
                label = painter.fontMetrics().elidedText(
                    f"{m.name}  ·  {m.rows} × {m.cols}",
                    Qt.TextElideMode.ElideRight,
                    int(span) - 4,
                )
                painter.setPen(color)
                painter.drawText(
                    QRectF(left + 2, box.top() - 22, span - 4, 19),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    label,
                )
                label_width = painter.fontMetrics().horizontalAdvance(label)
                self.map_labels.append(
                    (QRectF(left + 2, box.top() - 22, label_width, 19), m)
                )
                label_end = left + label_width + 4

    def maps_at(self, position):
        labels = [m for box, m in self.map_labels if box.contains(position)]
        if labels:
            return labels
        box = self.plot_box()
        if box.top() - 3 <= position.y() <= box.bottom():
            return maps_at_pixel(
                self.view.wave_page,
                self.start,
                self.count,
                self.view.model.width,
                box,
                position.x(),
            )
        return []

    def address_at(self, x):
        pos = max(0, min(1, (x - 9) / max(1, self.width() - 18)))
        return self.start + round(pos * (self.count - 1)) * self.view.model.width

    def candidate_tip(self, offset):
        names = [
            f"{m.name}  ·  {m.rows} × {m.cols}  ·  0x{m.offset:X}–0x{m.end - 1:X}"
            for m in islice(
                self.view.wave_page.candidates_in(
                    offset, offset + self.view.model.width
                ),
                5,
            )
        ]
        return f"Sample 0x{offset:X}\n" + "\n".join(names) if names else ""

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip and self.count:
            tip = self.candidate_tip(self.address_at(event.pos().x()))
            if tip:
                QToolTip.showText(event.globalPos(), tip, self)
                return True
        return super().event(event)

    def mousePressEvent(self, event):
        if not self.count:
            return
        hits = self.maps_at(event.position())
        if (
            hits
            and not event.modifiers()
            and event.button() == Qt.MouseButton.LeftButton
        ):
            self._map_press = event.position(), hits
        elif event.button() != Qt.MouseButton.RightButton or not hits:
            self.addressPicked.emit(self.address_at(event.position().x()))
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._map_press is not None and event.button() == Qt.MouseButton.LeftButton:
            pos, maps = self._map_press
            self._map_press = None
            if (
                event.position() - pos
            ).manhattanLength() < QApplication.startDragDistance():
                self.view.wave_page.choose_map_to_open(
                    maps, event.globalPosition().toPoint()
                )
            else:
                self.addressPicked.emit(self.address_at(event.position().x()))
            event.accept()

    def contextMenuEvent(self, event):
        hits = self.maps_at(event.pos())
        if hits:
            self.view.wave_page.choose_map_to_open(
                hits, event.globalPos(), context=True
            )
            event.accept()
        else:
            super().contextMenuEvent(event)


class OverviewData(QObject):
    """Whole-file spans and one change mask shared by both navigation bars."""

    changed = Signal()

    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.map_spans = ()
        self.data_areas = ()
        self.cache_key = None
        self._mask = bytearray()
        self._pixel_cache = {}
        self._span_cache = {}

    def set_maps(self, maps):
        self.map_spans = self.merged((m.offset, m.end) for m in maps)
        self._span_cache.clear()
        self.changed.emit()

    def set_data_areas(self, ranges):
        size = len(self.view.model.doc.data) if self.view.model.doc else 0
        self.data_areas = self.merged(
            (max(0, start), min(size, end)) for start, end in ranges
        )
        self._span_cache.clear()
        self.changed.emit()

    @staticmethod
    def merged(ranges):
        spans = []
        for start, end in sorted(ranges):
            if end <= start:
                continue
            if spans and start <= spans[-1][1]:
                spans[-1] = (spans[-1][0], max(end, spans[-1][1]))
            else:
                spans.append((start, end))
        return tuple(spans)

    def span_tracks(self, width, size):
        key = width, size
        if key not in self._span_cache:
            if len(self._span_cache) >= 4:
                self._span_cache.pop(next(iter(self._span_cache)))
            # Collapse different file intervals that cover the same display pixels.
            self._span_cache[key] = tuple(
                self.merged(
                    (s * width // size, (e * width + size - 1) // size)
                    for s, e in ranges
                )
                for ranges in (self.data_areas, self.map_spans)
            )
        return self._span_cache[key]

    def change_mask(self):
        doc = self.view.model.doc
        if doc is None:
            return bytearray()
        key = (doc, doc.byte_revision)
        if key == self.cache_key:
            return self._mask
        incremental = self.cache_key == (doc, doc.byte_revision - 1)
        self.cache_key = key
        self._pixel_cache.clear()
        if not incremental:
            self._mask = bytearray()
            if doc.original == doc.data:
                return self._mask
        if not self._mask:
            self._mask = bytearray(len(doc.data))
        spans = doc.last_byte_ranges if incremental else [(0, len(doc.data))]
        for start, end in spans:
            # XOR in bounded C-level blocks. Painting never materializes an Edit
            # or a Python tuple for every individual changed byte in the file.
            for lo in range(start, end, 65536):
                hi = min(lo + 65536, end)
                a, b = doc.original[lo:hi], doc.data[lo:hi]
                if a == b:
                    self._mask[lo:hi] = bytes(hi - lo)
                else:
                    changed = int.from_bytes(a, "little") ^ int.from_bytes(b, "little")
                    self._mask[lo:hi] = changed.to_bytes(hi - lo, "little").translate(
                        _NONZERO
                    )
        return self._mask

    def changed_ranges(self):
        mask = self.change_mask()
        spans = []
        start = mask.find(b"\1")
        while start >= 0:
            end = mask.find(b"\0", start)
            if end < 0:
                spans.append((start, len(mask)))
                break
            spans.append((start, end))
            start = mask.find(b"\1", end + 1)
        return spans

    def next_change(self, current, direction):
        mask = self.change_mask()
        if not mask:
            return None
        boundary = b"\0\1"
        if direction > 0:
            hit = mask.find(boundary, max(0, current))
            if hit >= 0:
                return hit + 1
            first = mask.find(b"\1")
            return first if first >= 0 else None
        hit = mask.rfind(boundary, 0, max(0, current))
        if hit >= 0:
            return hit + 1
        if current > 0 and mask[0]:
            return 0
        hit = mask.rfind(boundary)
        return hit + 1 if hit >= 0 else (0 if mask[0] else None)

    def marker_pixels(self, width):
        mask = self.change_mask()
        if width in self._pixel_cache:
            return self._pixel_cache[width]
        pixels = []
        if not mask or not width:
            return pixels
        n = len(mask)
        first = None
        for x in range(width):
            lo = x * n // width
            hi = ((x + 1) * n + width - 1) // width
            on = mask.find(b"\1", lo, hi) >= 0
            if on and first is None:
                first = x
            elif not on and first is not None:
                pixels.append((first, x))
                first = None
        if first is not None:
            pixels.append((first, width))
        if len(self._pixel_cache) >= 4:
            self._pixel_cache.pop(next(iter(self._pixel_cache)))
        self._pixel_cache[width] = pixels
        return pixels


class FileOverview(QWidget):
    """Navigate the complete file while preserving the scale of the current view."""

    addressPicked = Signal(object)

    def __init__(self, view, model, waveform=None):
        super().__init__()
        self.view = view
        self.model = model
        self.waveform = waveform
        self._dragging = False
        self._last_picked = None
        self.setFixedHeight(37)
        self.setMouseTracking(True)
        self.setAccessibleName("Data area and file navigation")
        self.setToolTip("Click or drag to an address at the current zoom.")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        model.changed.connect(self.update)

    def set_maps(self, maps):
        self.model.set_maps(maps)

    def changed_ranges(self):
        return self.model.changed_ranges()

    def next_change(self, current, direction):
        return self.model.next_change(current, direction)

    def marker_pixels(self, width):
        return self.model.marker_pixels(width)

    @property
    def file_size(self):
        doc = self.view.model.doc
        return len(doc.data) if doc else 0

    def address_at(self, x):
        if x >= self.width() - 1:
            return max(0, self.file_size - 1)
        return max(0, int(x * self.file_size / max(1, self.width())))

    def view_range(self):
        if self.waveform is not None:
            w = self.waveform
            return w.offset(w.start), w.offset(w.start + w.count)
        table, model = self.view.table, self.view.model
        row_size = model.columns * model.width
        top = max(0, table.rowAt(0))
        last = table.rowAt(max(0, table.viewport().height() - 1))
        if last < 0:
            last = min(model.rowCount() - 1, top + table.visible_rows())
        return max(0, model.visible_first + top * row_size), min(
            self.file_size, model.visible_first + (last + 1) * row_size
        )

    def cursor_offset(self):
        if self.waveform is not None:
            if self.waveform.navigation_sample is not None:
                return self.waveform.offset(self.waveform.navigation_sample)
            return self.waveform.cursor_offset()
        return self.view.selected_offset()

    def span_pixels(self, start, end):
        size = max(1, self.file_size)
        x = min(self.width() - 1, start * self.width() // size)
        edge = min(self.width(), (end * self.width() + size - 1) // size)
        return x, max(1, edge - x)

    def paintEvent(self, event):
        p = QPainter(self)
        p.fillRect(self.rect(), BG)
        size = self.file_size
        if not size:
            return
        first, end = self.view_range()
        p.setPen(INK)
        title = f"Data area   ·   File 0x0–0x{size - 1:X}"
        if not self.model.data_areas:
            title += "   ·   No areas reported"
        p.drawText(
            QRect(3, 0, self.width() - 6, 17),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            title,
        )
        if self.width() > 610 and end > first:
            p.drawText(
                QRect(3, 0, self.width() - 6, 17),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"View 0x{first:X}–0x{end - 1:X}    ·    Cursor 0x{self.cursor_offset():X}",
            )
        p.fillRect(0, 18, self.width(), 18, OUTSIDE_AREA)
        areas, maps = self.model.span_tracks(self.width(), size)
        for left, right in areas:
            p.fillRect(left, 18, right - left, 18, AREA)
        for left, right in maps:
            p.fillRect(left, 21, right - left, 4, MAP)
        for left, right in self.marker_pixels(self.width()):
            p.fillRect(left, 28, right - left, 4, EDITED)
        if end > first:
            x, width = self.span_pixels(first, end)
            p.setPen(SELECTION)
            p.drawRect(x, 18, max(1, width - 1), 17)
        pos = self.span_pixels(self.cursor_offset(), self.cursor_offset() + 1)[0]
        p.setPen(INK)
        p.drawLine(pos, 17, pos, 36)

    def tooltip_at(self, x):
        address = self.address_at(x)
        location = (
            "Outside reported data areas"
            if self.model.data_areas
            else "No data areas reported"
        )
        for start, end in self.model.data_areas:
            if start <= address < end:
                location = f"Data area 0x{start:X}–0x{end - 1:X}"
                break
        return (
            f"0x{address:X}   ·   {location}\nBlue: data area · Grey: other bytes · Teal: maps · Orange: edits\n"
            "Outline: visible range · Black line: cursor\nClick or drag to navigate at the current zoom."
        )

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip and self.file_size:
            QToolTip.showText(event.globalPos(), self.tooltip_at(event.pos().x()), self)
            return True
        return super().event(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.file_size:
            self._dragging = True
            self._last_picked = None
            self.pick(event.position().x())
            event.accept()

    def pick(self, x):
        address = self.address_at(x)
        if address != self._last_picked:
            self._last_picked = address
            self.addressPicked.emit(address)

    def mouseMoveEvent(self, event):
        if (
            self._dragging
            and event.buttons() & Qt.MouseButton.LeftButton
            and self.file_size
        ):
            self.pick(event.position().x())
            event.accept()

    def mouseReleaseEvent(self, event):
        if self._dragging and event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False
            self.pick(event.position().x())
            event.accept()


class HexView(QWidget):
    selectionChanged = Signal()
    createRequested = Signal()

    def __init__(self):
        super().__init__()
        self.model = HexModel()
        self.table = HexTable(self.model)
        header = HexColumnHeader(self.table)
        header.setSectionsClickable(True)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setHorizontalHeader(header)
        # Native header painting otherwise calls flags() on every offscreen row to
        # test if its column is selected, including when a hidden tab is shown.
        header.setSelectionModel(QItemSelectionModel(self.model, header))
        header.sectionClicked.connect(self.table.select_file_column)
        self.table.selectionModel().selectionChanged.connect(header.viewport().update)
        self.table.setAlternatingRowColors(True)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ContiguousSelection)
        self.table.setWordWrap(False)
        self.model.fixed.setPointSizeF(max(12.0, self.table.font().pointSizeF() + 2))
        self.table.setFont(self.model.fixed)
        self.table.verticalHeader().setDefaultSectionSize(self.table.fontMetrics().height() + 9)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.wave = Waveform(self)
        self.wave_page = FileWaveform()
        self.wave_page.createRequested.connect(self.createRequested)
        self.wave_page.selectionChanged.connect(self.selectionChanged)
        self.overview_data = OverviewData(self)
        self.overview = FileOverview(self, self.overview_data)
        self.overview.addressPicked.connect(self.center_on_address)
        self.wave_page.overview = FileOverview(self, self.overview_data, self.wave_page)
        self.wave_page.layout().insertWidget(1, self.wave_page.overview)
        self.wave_page.overview.addressPicked.connect(self.wave_page.center_on_address)
        self.wave_page.windowChanged.connect(self.wave_page.overview.update)
        self.wave_page.selectionChanged.connect(self.wave_page.overview.update)
        self.bits = QComboBox()
        self.bits.addItems(["8 bit", "16 bit", "32 bit"])
        self.bits.setCurrentIndex(1)
        self.order = QComboBox()
        self.order.addItems(["Little endian", "Big endian"])
        self.numbers = QComboBox()
        self.numbers.addItems(["Hex", "Decimal"])
        self.source = QComboBox()
        self.source.addItems(["Working", "Original", "Difference"])
        self.col_count = QSpinBox()
        self.col_count.setRange(1, 128)
        self.col_count.setValue(12)
        top = QHBoxLayout()
        for w in (
            self.bits,
            self.order,
            self.numbers,
            self.source,
            QLabel("Columns"),
            self.col_count,
        ):
            top.addWidget(w)
        top.addStretch()
        create = QPushButton("Create map…")
        create.clicked.connect(self.createRequested)
        top.addWidget(create)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 8)
        lay.addLayout(top)
        lay.addWidget(self.overview)
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        grid = QWidget()
        grid_row = QHBoxLayout(grid)
        grid_row.setContentsMargins(0, 0, 0, 0)
        grid_row.setSpacing(0)
        grid_row.addWidget(self.table)
        grid_row.addWidget(self.table.file_scroll)
        self.splitter.addWidget(grid)
        self.splitter.addWidget(self.wave)
        self.splitter.setSizes([620, 380])
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        lay.addWidget(self.splitter, 1)
        for combo in (self.bits, self.order, self.numbers, self.source):
            combo.currentIndexChanged.connect(self.reconfigure)
        self.col_count.valueChanged.connect(self.reconfigure)
        self.table.verticalScrollBar().valueChanged.connect(self.wave.update)
        self.table.file_scroll.valueChanged.connect(self.wave.update)
        self.table.verticalScrollBar().valueChanged.connect(self.overview.update)
        self.table.file_scroll.valueChanged.connect(self.overview.update)
        self.table.file_scroll.rangeChanged.connect(self.overview.update)
        self.model.modelReset.connect(self.wave.update)
        self.model.modelReset.connect(self.overview.update)
        self.wave.addressPicked.connect(self.goto)
        self.table.selectionModel().selectionChanged.connect(self.selectionChanged)
        self.selectionChanged.connect(self.overview.update)

    def set_document(self, doc):
        self.model.doc = doc
        self.overview_data.set_maps(())
        self.overview_data.set_data_areas(())
        self.row_anchor = 0
        self.reconfigure(keep=False)
        self.wave_page.set_document(doc)

    def set_data_areas(self, ranges):
        """Set file-relative byte intervals. The end of each interval is exclusive."""
        self.overview_data.set_data_areas(ranges)

    def waveform_definition(self):
        return self.wave_page.definition()

    def waveform_bounds(self):
        return self.wave_page.bounds()

    def show_waveform_range(self, definition):
        self.wave_page.focus_map(definition)

    def set_candidates(self, definitions):
        self.wave_page.set_candidates(definitions)
        self.wave.map_labels.clear()
        self.wave.update()

    def align_rows(self, reset=False):
        self.row_anchor = 0 if reset else self.selected_offset()
        self.reconfigure()

    def reconfigure(self, *_, keep=True):
        offset = self.selected_offset() if keep else 0
        self.model.source = self.source.currentText()
        self.model.configure(
            self.model.doc,
            [1, 2, 4][self.bits.currentIndex()],
            ["little", "big"][self.order.currentIndex()],
            self.col_count.value(),
            [16, 10][self.numbers.currentIndex()],
            self.row_anchor,
        )
        maximum = (1 << (8 * self.model.width)) - 1
        if self.model.source == "Difference":
            widest = f"-{maximum}"
        elif self.model.radix == 10:
            widest = str(maximum)
        else:
            widest = "F" * (2 * self.model.width)
        header = self.table.horizontalHeader()
        last_heading = f"+{(self.model.columns - 1) * self.model.width:02X}"
        cell_width = self.table.fontMetrics().horizontalAdvance(widest) + 18
        header.setMinimumSectionSize(max(cell_width, header.fontMetrics().horizontalAdvance(last_heading) + 12))
        self.table.configure_scroll()
        self.goto(offset, exact=False)
        self.wave.update()

    def selected_offset(self):
        return self.table.current_offset()

    def selection_geometry(self):
        rect = self.table.global_selection()
        if not rect:
            return self.selected_offset(), 1, 1, 0
        top, left, bottom, right = rect
        rows, cols = bottom - top + 1, right - left + 1
        offset = self.model.first + (top * self.model.columns + left) * self.model.width
        stride = (
            self.model.columns * self.model.width
            if rows > 1 and cols != self.model.columns
            else 0
        )
        return offset, rows, cols, stride

    def goto(self, offset, *, exact=True):
        if not self.model.doc or not self.model.rowCount():
            return
        offset = min(max(0, offset), len(self.model.doc.data) - 1)
        if exact and (offset - self.model.first) % self.model.width:
            self.bits.setCurrentIndex(0)
        cell = max(
            (offset - self.model.first) // self.model.width,
            (-self.model.first + self.model.width - 1) // self.model.width,
        )
        row, col = divmod(cell, self.model.columns)
        self.table.choose(row, col)
        self.wave.update()
        self.overview.update()

    def center_on_address(self, offset):
        if self.model.doc and self.model.doc.data:
            row = (offset - self.model.first) // (self.model.columns * self.model.width)
            if (
                self.table.scroll_file(row - self.table.visible_rows() // 2)
                is not False
            ):
                self.goto(offset, exact=False)

    def refresh(self):
        self.table.viewport().update()
        self.overview.update()
        self.wave_page.overview.update()
        self.wave.update()
        self.wave_page.refresh()
