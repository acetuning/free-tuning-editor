"""Address-based 2D view of a whole firmware image."""

import math
import sys
from array import array
from bisect import bisect_right

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QScrollBar,
    QSizePolicy,
    QSpinBox,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .maps import CODECS, FORMATS, MapDef
from .plot_colors import (
    BG,
    GRID,
    INK,
    MAP,
    MUTED,
    ORIGINAL,
    ROW_GUIDE,
    SELECTION,
    SELECTION_FILL,
    TRACE,
)
from .plot_input import install_zoom_shortcuts, native_scroll, wheel_pixels, zoom_step

DEFAULT_VISIBLE_SAMPLES = 2048
COMMON_ROWS = (4, 6, 8, 10, 12, 14, 16, 18, 20, 24, 32)
COMMON_COLS = (6, 8, 10, 12, 14, 16, 18, 20, 24, 28, 32, 36, 40, 48, 64)


def samples_from(data, origin, dtype, endian):
    """Use a native typed view, converting byte order once when necessary."""
    fmt = FORMATS[dtype]
    width = CODECS[dtype, endian].size
    size = max(0, (len(data) - origin) // width) * width
    raw = memoryview(data)[origin : origin + size]
    if width == 1 or endian == sys.byteorder:
        return raw.cast(fmt)
    converted = array(fmt)
    converted.frombytes(raw)
    converted.byteswap()
    return memoryview(converted)


def shape_choices(values, first, count):
    """Rank exact divisors using the original editor's geometry and smoothness scores."""
    choices = [(1, count)]
    if count > 1:
        choices.append((count, 1))
    for divisor in range(2, math.isqrt(count) + 1):
        if count % divisor == 0:
            quotient = count // divisor
            choices.append((divisor, quotient))
            if divisor != quotient:
                choices.append((quotient, divisor))
    if len(choices) <= 2:
        return choices
    # Evaluate all cells of small calibrations and a deterministic sample of large selections.
    # Quantization here affects only the suggested table width; every geometry covers all cells.
    for_scale = values[first : first + count : max(1, count // 1024)]
    finite = [v for v in for_scale if math.isfinite(v)]
    span = max(1, max(finite) - min(finite)) if finite else 1

    def preference(n, common):
        distance = min(abs(n - v) for v in common)
        return (1.2, 0.7, 0.35)[distance] if distance < 3 else 0

    def score(shape):
        rows, cols = shape
        if min(shape) == 1:
            return -20 + (cols > rows)
        aspect = cols / rows
        points = 4.5
        points += (
            1.75
            if 1.1 <= aspect <= 4.5
            else 0.35
            if 4.5 < aspect <= 8
            else -1.8
            if aspect > 8
            else -0.35
        )
        points += preference(rows, COMMON_ROWS) + preference(cols, COMMON_COLS)
        points += 0.5 if min(shape) >= 4 else 0
        points -= 1 if rows > 64 or cols > 128 else 0
        row_sum = col_sum = 0
        row_count = col_count = 0
        for i in range(0, count, max(1, count // 1024)):
            v = values[first + i]
            if not math.isfinite(v):
                continue
            if i % cols + 1 < cols:
                n = values[first + i + 1]
                if math.isfinite(n):
                    row_sum += abs(n - v)
                    row_count += 1
            if i + cols < count:
                n = values[first + i + cols]
                if math.isfinite(n):
                    col_sum += abs(n - v)
                    col_count += 1
        hr = 1 / (1 + 6 * row_sum / (max(1, row_count) * span))
        vr = 1 / (1 + 6 * col_sum / (max(1, col_count) * span))
        return points + 4.5 * (0.55 * hr + 0.45 * vr + 0.35 * min(hr, vr))

    return sorted(choices, key=lambda s: (score(s), s[1] >= s[0], min(s)), reverse=True)


_BLOCK = 128


def row_guides(start, count, columns, origin, pixels):
    """Keep row beginnings phase-aligned even when individual rows are subpixel."""
    every = max(1, math.ceil(5 * max(0, count - 1) / (columns * max(1, pixels))))
    step = columns * every
    return every, range(start + (origin - start) % step, start + count, step)


def _extrema(samples, first, end, floating):
    part = samples[first:end]
    if floating:
        part = [v for v in part if math.isfinite(v)]
    if not part:
        return None
    if len(part) == 1:
        return part[0], part[0]
    return min(part), max(part)


def envelope(samples, start, count, pixels, floating, blocks=None):
    """Exact pixel extrema, reusing aligned source blocks across pan and zoom."""
    bins = max(1, min(pixels, count))
    result = []
    for col in range(bins):
        a = start + col * count // bins
        b = start + (col + 1) * count // bins
        if blocks is None or b - a < 2 * _BLOCK:
            extrema = _extrema(samples, a, b, floating)
        else:
            left = (a + _BLOCK - 1) // _BLOCK
            right = b // _BLOCK
            parts = [
                _extrema(samples, a, left * _BLOCK, floating),
                _extrema(samples, right * _BLOCK, b, floating),
            ]
            for block in range(left, right):
                if block not in blocks:
                    blocks[block] = _extrema(
                        samples, block * _BLOCK, (block + 1) * _BLOCK, floating
                    )
                parts.append(blocks[block])
            valid = [item for item in parts if item is not None]
            extrema = (
                (min(v[0] for v in valid), max(v[1] for v in valid)) if valid else None
            )
        if extrema is not None:
            result.append(((a + b - 1) * 0.5 - start, *extrema))
    return result


def maps_at_pixel(page, first, count, step, box, x):
    """Hit-test the plotted file interval, including subpixel-wide map markers."""
    if not count or x < box.left() or x > box.right() + 1:
        return []
    if count == 1:
        return list(page.candidates_in(first, first + step))
    bytes_per_pixel = (count - 1) * step / max(1, box.width())
    byte = first + (x - box.left()) * bytes_per_pixel
    low = max(first, math.floor(byte - bytes_per_pixel) - step)
    high = min(first + count * step, math.ceil(byte + bytes_per_pixel) + step)
    matches = []
    for m in page.candidates_in(low, high):
        x0 = math.floor(max(box.left(), min(box.right(), box.left() + (m.offset - first) / bytes_per_pixel)))
        x1 = math.ceil(min(box.right() + 1, box.left() + (m.end - first) / bytes_per_pixel))
        if x0 <= x < max(x0 + 1, x1):
            matches.append(m)
    return matches


class SignalCanvas(QWidget):
    def __init__(self, page):
        super().__init__(page)
        self.page = page
        self.press = None
        self.press_hits = ()
        self.map_labels = []
        self.panning = None
        self.scroll_remainder = 0.0
        self.scroll_context = None
        self.traces = {}
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(250, 140)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setToolTip(
            "Click a marked map to open it. Drag across samples to select a range, or click two endpoints starting outside a map. Shift-click adjusts the end. Scroll or middle-drag to pan. Ctrl + / − zooms."
        )

    def lanes(self):
        p = self.page
        n = max(1, min(int(p.lanes.currentText()), p.count))
        lane_height = self.height() / n
        for row in range(n):
            start = p.start + row * p.count // n
            count = p.start + (row + 1) * p.count // n - start
            top = lane_height * row
            yield (
                start,
                count,
                QRectF(
                    55, top + 15, max(1, self.width() - 76), max(1, lane_height - 35)
                ),
            )

    def sample_at(self, position):
        if not self.page.count:
            return None
        lanes = list(self.lanes())
        lane = min(
            len(lanes) - 1,
            max(0, int(position.y() * len(lanes) / max(1, self.height()))),
        )
        start, count, box = lanes[lane]
        t = min(1, max(0, (position.x() - box.left()) / box.width()))
        return start + round(t * (count - 1))

    def point_for(self, sample):
        for start, count, box in self.lanes():
            if start <= sample < start + count:
                return QPointF(
                    box.left() + (sample - start) / max(1, count - 1) * box.width(),
                    box.center().y(),
                )
        return None

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), BG)
        p = self.page
        if not p.count:
            painter.setPen(MUTED)
            painter.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "No complete samples at this data width.",
            )
            return
        lanes = list(self.lanes())
        key = (
            p.doc,
            p.doc.byte_revision,
            p.dtype(),
            p.endian(),
            p.origin,
            p.display.currentText(),
            self.width(),
            p.start,
            p.count,
            len(lanes),
        )
        if key != self.traces.get("key"):
            sources = p.sources()
            graphs = []
            for start, count, box in lanes:
                graphs.append(
                    [
                        (
                            color,
                            envelope(
                                points,
                                start,
                                count,
                                int(box.width()) + 1,
                                p.dtype().startswith("f"),
                                blocks,
                            ),
                        )
                        for points, color, blocks in sources
                    ]
                )
            self.traces = {"key": key, "graphs": graphs}
        raster_key = (self.height(), self.devicePixelRatioF(), p.candidate_revision)
        if self.traces.get("raster_key") != raster_key:
            ratio = self.devicePixelRatioF()
            pixmap = QPixmap(self.size() * ratio)
            pixmap.setDevicePixelRatio(ratio)
            pixmap.fill(BG)
            base = QPainter(pixmap)
            self.map_labels.clear()
            for (start, count, box), lines in zip(lanes, self.traces["graphs"]):
                self.paint_lane(base, start, count, box, lines)
            base.end()
            self.traces["raster"] = pixmap
            self.traces["raster_key"] = raster_key
        painter.drawPixmap(0, 0, self.traces["raster"])
        if columns := p.manual_columns.value():
            origin = 0 if p.anchor is None else p.anchor + (p.cursor < p.anchor)
            for start, count, box in lanes:
                every, guides = row_guides(start, count, columns, origin, box.width())
                path = QPainterPath()
                for idx in guides:
                    x = box.left() + (idx - start) * box.width() / max(1, count - 1)
                    path.moveTo(x, box.top())
                    path.lineTo(x, box.bottom())
                painter.setPen(QPen(ROW_GUIDE, 1, Qt.PenStyle.DotLine))
                painter.drawPath(path)
                if every > 1:
                    painter.setPen(ORIGINAL)
                    painter.drawText(QRectF(box.left(), box.top() - 15, box.width(), 15),
                                     Qt.AlignmentFlag.AlignCenter, f"Grid every {every:,} rows")
        if p.bounds():
            for start, count, box in lanes:
                self.paint_selection(painter, start, count, box)
        if p.navigation_sample is not None:
            for start, count, box in lanes:
                if start <= p.navigation_sample < start + count:
                    x = box.left() + (p.navigation_sample - start) * box.width() / max(1, count - 1)
                    painter.setPen(INK)
                    painter.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
                    break

    def paint_selection(self, painter, start, count, box):
        p = self.page
        width = p.width_bytes()
        first, last = p.offset(start), p.offset(start + count - 1)
        low, end = p.bounds()
        if low > last or end <= first:
            return

        def x(address):
            return box.left() + (address - first) // width * box.width() / max(
                1, count - 1
            )

        left, right = x(max(low, first)), x(min(end - width, last))
        painter.fillRect(
            QRectF(left - 1, box.top(), max(3, right - left + 2), box.height()),
            SELECTION_FILL,
        )
        painter.setPen(SELECTION)
        for address in (low, end - width):
            if first <= address <= last:
                xpos = x(address)
                painter.drawLine(QPointF(xpos, box.top()), QPointF(xpos, box.bottom()))

    def paint_lane(self, painter, start, count, box, lines):
        p = self.page
        first = p.offset(start)
        last = p.offset(start + count - 1)

        def xpos(idx):
            return box.left() + idx * box.width() / max(1, count - 1)

        painter.setPen(GRID)
        for n in range(5):
            x = box.left() + box.width() * n / 4
            painter.drawLine(QPointF(x, box.top()), QPointF(x, box.bottom()))
        painter.drawLine(box.bottomLeft(), box.bottomRight())
        bins = [series for color, series in lines if series]
        if bins:
            lo = min(min(v[1] for v in series) for series in bins)
            hi = max(max(v[2] for v in series) for series in bins)
            span = hi - lo
            # Scale only when subtraction exceeds the range of a finite float.
            scale = max(abs(lo), abs(hi)) if not math.isfinite(span) else 1
            floor = lo / scale if scale != 1 else lo
            span = hi / scale - floor if scale != 1 else span

            def ypos(val):
                value = val / scale if scale != 1 else val
                fraction = (value - floor) / span if span > 0 else 0.5
                return box.bottom() - box.height() * fraction

            for color, series in lines:
                painter.setPen(QPen(color, 1))
                path = QPainterPath()
                for i, (idx, low, high) in enumerate(series):
                    x = xpos(idx)
                    ly, hy = ypos(low), ypos(high)
                    if ly != hy:
                        painter.drawLine(QPointF(x, ly), QPointF(x, hy))
                    point = QPointF(x, (ly + hy) / 2)
                    if i == 0:
                        path.moveTo(point)
                    else:
                        path.lineTo(point)
                if len(series) == 1:
                    painter.drawPoint(path.currentPosition())
                else:
                    painter.drawPath(path)
            painter.setPen(MUTED)
            painter.drawText(
                QRectF(1, box.top(), 52, 17),
                Qt.AlignmentFlag.AlignRight,
                f"{hi:.4g}",
            )
            painter.drawText(
                QRectF(1, box.bottom() - 15, 52, 17),
                Qt.AlignmentFlag.AlignRight,
                f"{lo:.4g}",
            )
        painter.setPen(MUTED)
        painter.drawText(
            QRectF(box.left(), box.bottom() + 2, 120, 18),
            Qt.AlignmentFlag.AlignLeft,
            f"0x{first:X}",
        )
        painter.drawText(
            QRectF(box.right() - 120, box.bottom() + 2, 120, 18),
            Qt.AlignmentFlag.AlignRight,
            f"0x{last:X}",
        )
        # A compact candidate track remains readable even with thousands of ranges.
        previous_pixel = -1
        for m in p.candidates_in(first, last + p.width_bytes()):
            x0 = int(xpos(max(0, (m.offset - first) / p.width_bytes())))
            x1 = max(
                x0 + 1, int(xpos(min(count - 1, (m.end - first) / p.width_bytes())))
            )
            if x1 > previous_pixel:
                painter.fillRect(
                    QRectF(x0, box.top() - 5, x1 - x0, 3), MAP
                )
                previous_pixel = x1
            if x1 - x0 > 100:
                painter.setPen(MAP)
                label_box = QRectF(x0 + 3, box.top() + 1, x1 - x0 - 5, 17)
                painter.drawText(
                    label_box,
                    Qt.AlignmentFlag.AlignLeft,
                    m.name,
                )
                label_box.setWidth(min(label_box.width(), painter.fontMetrics().horizontalAdvance(m.name)))
                self.map_labels.append((label_box, m))

    def maps_at(self, position):
        labels = [m for box, m in self.map_labels if box.contains(position)]
        if labels:
            return labels
        for start, count, box in self.lanes():
            if box.top() - 5 <= position.y() <= box.bottom():
                return maps_at_pixel(self.page, self.page.offset(start), count, self.page.width_bytes(),
                                     box, position.x())
        return []

    def mousePressEvent(self, event):
        idx = self.sample_at(event.position())
        if idx is None:
            return
        p = self.page
        if event.button() == Qt.MouseButton.MiddleButton:
            self.panning = (event.position().x(), p.start)
            event.accept()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.setFocus()
            extend = p.pending or bool(
                event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                and p.anchor is not None
            )
            self.press = (event.position(), idx, extend)
            self.press_hits = self.maps_at(event.position()) if not extend and not event.modifiers() else ()
            if not self.press_hits:
                if not extend:
                    p.anchor = idx
                    p.template = None
                p.cursor = idx
                p.update_selection(final=False)
            event.accept()

    def mouseMoveEvent(self, event):
        idx = self.sample_at(event.position())
        if idx is None:
            return
        p = self.page
        if self.panning is not None:
            x, start = self.panning
            delta = (
                (x - event.position().x())
                * p.count
                / max(1, self.width() - 76)
                / int(p.lanes.currentText())
            )
            p.set_window(start + round(delta), p.count)
        elif self.press and event.buttons() & Qt.MouseButton.LeftButton:
            if self.press_hits:
                pos, start, _ = self.press
                if idx == start and (event.position() - pos).manhattanLength() < QApplication.startDragDistance():
                    return
                self.press_hits = ()
                p.anchor, p.template = start, None
            p.cursor = idx
            p.update_selection(final=False)
        else:
            p.hover.setText(f"0x{p.offset(idx):X}   ·   {p.values('working')[idx]:.8g}")

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self.panning = None
        elif event.button() == Qt.MouseButton.LeftButton and self.press:
            pos, start, extend = self.press
            self.press = None
            idx = self.sample_at(event.position())
            if idx is not None:
                dragged = (
                    idx != start
                    or (event.position() - pos).manhattanLength()
                    >= QApplication.startDragDistance()
                )
                if self.press_hits:
                    hits, self.press_hits = self.press_hits, ()
                    if not dragged:
                        self.page.choose_map_to_open(hits, event.globalPosition().toPoint())
                        event.accept()
                        return
                    self.page.anchor, self.page.template = start, None
                self.page.cursor = idx
                self.page.pending = not extend and not dragged
                self.page.update_selection(final=True)
            event.accept()

    def scroll_pixels(self, delta):
        p = self.page
        if not p.count or delta.isNull():
            return
        context = (p.doc, p.start, p.count, p.origin, p.dtype(), self.width(), p.lanes.currentIndex())
        if self.scroll_context != context:
            self.scroll_remainder = 0.0
        pixels = delta.x() if abs(delta.x()) > abs(delta.y()) else delta.y()
        lane_count = min(p.count, int(p.lanes.currentText()))
        shift = self.scroll_remainder - pixels * p.count / (lane_count * max(1, self.width() - 76))
        whole = math.trunc(shift)
        start = p.start + whole
        if whole:
            p.set_window(start, p.count)
        at_edge = (p.start == 0 and shift < 0) or (p.start + p.count >= p.total() and shift > 0)
        self.scroll_remainder = 0.0 if at_edge else shift - whole
        self.scroll_context = (p.doc, p.start, p.count, p.origin, p.dtype(), self.width(), p.lanes.currentIndex())

    def event(self, event):
        if native_scroll(event, self.scroll_pixels):
            return True
        return super().event(event)

    def wheelEvent(self, event):
        if event.phase() == Qt.ScrollPhase.ScrollBegin:
            self.scroll_remainder = 0.0
        self.scroll_pixels(wheel_pixels(self, event))
        event.accept()

    def keyPressEvent(self, event):
        p = self.page
        key = event.key()
        if key == Qt.Key.Key_Escape:
            p.clear_selection()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right) and p.total():
            direction = 1 if key == Qt.Key.Key_Right else -1
            cursor = p.cursor if p.cursor is not None else p.navigation_sample
            if cursor is None:
                cursor = p.start
            new = max(0, min(p.total() - 1, cursor + direction))
            if (
                not event.modifiers() & Qt.KeyboardModifier.ShiftModifier
                or p.anchor is None
            ):
                p.anchor = new
            p.cursor = new
            p.pending = False
            p.reveal(new)
            p.update_selection(final=True)
        else:
            super().keyPressEvent(event)
            return
        event.accept()

    def contextMenuEvent(self, event):
        hits = self.maps_at(event.pos())
        if hits:
            self.page.choose_map_to_open(hits, event.globalPos(), context=True)
            event.accept()
            return
        menu = QMenu(self)
        create = menu.addAction("Create map from selection…")
        create.setEnabled(self.page.create.isEnabled())
        create.triggered.connect(self.page.createRequested)
        zoom = menu.addAction("Zoom to selection")
        zoom.setEnabled(self.page.anchor is not None)
        zoom.triggered.connect(self.page.zoom_selection)
        menu.addAction("Show whole file", self.page.fit_file)
        menu.exec(event.globalPos())


class FileWaveform(QWidget):
    createRequested = Signal()
    selectionChanged = Signal()
    windowChanged = Signal()
    mapOpenRequested = Signal(object)
    mapContextRequested = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.doc = None
        self.start = self.count = self.origin = 0
        self.navigation_sample = None
        self._selection_position = (None, None)
        self._window_width = 2
        self.anchor = self.cursor = self.template = None
        self.pending = False
        self._data_key = None
        self._buffer_revision = None
        self._same_source = True
        self._buffers = {}
        self._blocks = {}
        self.candidate_revision = 0
        self._shapes_key = None
        self._candidates = []
        self._starts, self._maxends = [], []
        self.type_box, self.order, self.display, self.lanes = (
            QComboBox() for _ in range(4)
        )
        self.type_box.addItems(
            ["u8", "i8", "u16", "i16", "u32", "i32", "f32", "u64", "i64", "f64"]
        )
        self.type_box.setCurrentText("u16")
        for label, key in [("Little endian", "little"), ("Big endian", "big")]:
            self.order.addItem(label, key)
        self.display.addItems(["Working + original", "Working", "Original"])
        self.lanes.addItems(["1", "2", "4", "8"])
        self.hover = QLabel()
        self.nav = QLineEdit(placeholderText="Hex offset")
        self.nav.setMaximumWidth(105)
        self.nav.returnPressed.connect(self.go_to_address)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        top = QHBoxLayout()
        for widget in (
            self.type_box,
            self.order,
            self.display,
            QLabel("Plot rows"),
            self.lanes,
        ):
            top.addWidget(widget)
        top.addStretch()
        top.addWidget(self.nav)
        goto = QPushButton("Go to")
        goto.clicked.connect(self.go_to_address)
        top.addWidget(goto)
        layout.addLayout(top)
        self.canvas = SignalCanvas(self)
        layout.addWidget(self.canvas, 1)
        self.scroll = QScrollBar(Qt.Orientation.Horizontal)
        self.scroll.valueChanged.connect(self.scroll_to)
        layout.addWidget(self.scroll)
        zoom = QHBoxLayout()
        for label, action in (
            ("−", lambda: self.zoom(2)),
            ("+", lambda: self.zoom(0.5)),
            ("Whole file", self.fit_file),
            ("Zoom to selection", self.zoom_selection),
        ):
            btn = QPushButton(label)
            btn.clicked.connect(action)
            zoom.addWidget(btn)
        zoom.addWidget(self.hover)
        zoom.addStretch()
        zoom.addWidget(QLabel("Columns"))
        self.manual_columns = QSpinBox()
        self.manual_columns.setRange(0, 2_147_483_647)
        self.manual_columns.setSpecialValueText("Auto")
        self.manual_columns.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.manual_columns.setKeyboardTracking(False)
        self.manual_columns.installEventFilter(self)
        self.manual_columns.lineEdit().installEventFilter(self)
        self.manual_columns.setFixedWidth(self.fontMetrics().horizontalAdvance("0000000") + 12)
        self.manual_columns.setToolTip("Set samples per map row, or choose Auto to use Map shape.")
        fewer, more = QToolButton(), QToolButton()
        fewer.setText("‹")
        more.setText("›")
        for button, step, name in ((fewer, -1, "Fewer columns (W)"), (more, 1, "More columns (M)")):
            button.setAccessibleName(name)
            button.setToolTip(name)
            button.clicked.connect(lambda checked=False, direction=step: self.nudge_columns(direction))
        for widget in (fewer, self.manual_columns, more):
            zoom.addWidget(widget)
        auto = QToolButton()
        auto.setText("Auto")
        auto.setToolTip("Restore the Map shape choices")
        auto.clicked.connect(lambda: self.manual_columns.setValue(0))
        zoom.addWidget(auto)
        layout.addLayout(zoom)
        row = QHBoxLayout()
        self.first, self.last = QLineEdit(), QLineEdit()
        for label, field in (("First sample", self.first), ("Last sample", self.last)):
            field.setMaximumWidth(112)
            field.setPlaceholderText("0x…")
            field.setToolTip(
                "File offset of the first byte of this sample, in hexadecimal."
            )
            field.returnPressed.connect(self.apply_addresses)
            row.addWidget(QLabel(label))
            row.addWidget(field)
        pick = QPushButton("Set range")
        pick.clicked.connect(self.apply_addresses)
        row.addWidget(pick)
        row.addWidget(QLabel("Map shape"))
        self.shapes = QComboBox()
        self.shapes.setToolTip(
            "Rows × columns. Each choice spans the entire selection."
        )
        row.addWidget(self.shapes)
        self.manual_shape = QLabel()
        row.addWidget(self.manual_shape)
        self.align_end = QPushButton()
        self.align_end.clicked.connect(self.align_row_end)
        row.addWidget(self.align_end)
        row.addStretch()
        self.create = QPushButton("Create map")
        self.create.clicked.connect(self.createRequested)
        row.addWidget(self.create)
        layout.addLayout(row)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.lanes.currentIndexChanged.connect(self.canvas.update)
        self.display.currentIndexChanged.connect(self.render_changed)
        self.type_box.currentIndexChanged.connect(self.encoding_changed)
        self.order.currentIndexChanged.connect(self.encoding_changed)
        self.manual_columns.valueChanged.connect(lambda: self.update_selection(final=self.canvas.press is None))
        install_zoom_shortcuts(self, lambda step: self.zoom(0.5 if step > 0 else 2))
        self.update_selection(final=True)

    def keyPressEvent(self, event):
        step = zoom_step(event)
        if step:
            self.zoom(0.5 if step > 0 else 2)
            event.accept()
        elif event.key() in (Qt.Key.Key_W, Qt.Key.Key_M) and event.modifiers() in (
            Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier
        ):
            self.nudge_columns(1 if event.key() == Qt.Key.Key_M else -1)
            event.accept()
        else:
            super().keyPressEvent(event)

    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Type.KeyPress
            and event.key() in (Qt.Key.Key_W, Qt.Key.Key_M)
            and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier)
        ):
            self.manual_columns.interpretText()
            self.nudge_columns(1 if event.key() == Qt.Key.Key_M else -1)
            return True
        return super().eventFilter(watched, event)

    def nudge_columns(self, step):
        if not self.total():
            return
        shape = self.shapes.currentData()
        if self.manual_columns.value():
            columns = self.manual_columns.value()
        elif shape == "template":
            columns = self.template.cols
        elif shape:
            columns = shape[1]
        else:
            columns = 16
        self.manual_columns.setValue(min(self.manual_columns.maximum(), max(1, columns + step)))

    def _reset_columns(self):
        self.manual_columns.blockSignals(True)
        self.manual_columns.setValue(0)
        self.manual_columns.blockSignals(False)

    def _whole_row_end(self, columns):
        """Prefer completing the final row in the selection's original direction."""
        direction = 1 if self.cursor >= self.anchor else -1
        count = abs(self.cursor - self.anchor) + 1
        rows, partial = divmod(count, columns)
        if not partial:
            return None
        expanded = self.cursor + direction * (columns - partial)
        if 0 <= expanded < self.total():
            return expanded
        return self.cursor - direction * partial if rows else None

    def align_row_end(self):
        columns = self.manual_columns.value()
        if not columns or self.anchor is None or self.pending:
            return
        end = self._whole_row_end(columns)
        if end is not None:
            self.cursor = end
            self.update_selection(final=True)
            self.reveal(end)

    def set_document(self, doc):
        self.doc = doc
        self._reset_columns()
        self.origin = 0
        self._data_key = None
        self._buffers.clear()
        self.canvas.traces.clear()
        self.set_candidates([])
        self.clear_selection()
        self.set_window(0, DEFAULT_VISIBLE_SAMPLES)

    def set_candidates(self, definitions):
        self.candidate_revision += 1
        self.canvas.map_labels.clear()
        self._candidates = sorted(definitions, key=lambda m: m.offset)
        self._starts = []
        self._maxends = []
        last_end = 0
        for m in self._candidates:
            self._starts.append(m.offset)
            last_end = max(last_end, m.end)
            self._maxends.append(last_end)
        self.canvas.update()

    def candidates_in(self, first, end):
        left = bisect_right(self._maxends, first)
        right = bisect_right(self._starts, end - 1)
        return (m for m in self._candidates[left:right] if m.end > first)

    def choose_map_to_open(self, options, global_point, *, context=False):
        maps = list(dict.fromkeys(options))
        if not maps:
            return
        chosen = maps[0]
        if len(maps) > 1:
            menu = QMenu("Open map", self)
            for m in maps:
                action = menu.addAction(f"{m.name}   ·   {m.rows} × {m.cols}   ·   0x{m.offset:X}–0x{m.end - 1:X}")
                action.setData(m)
            action = menu.exec(global_point)
            if action is None:
                return
            chosen = action.data()
        if context:
            self.mapContextRequested.emit(chosen, global_point)
        else:
            self.mapOpenRequested.emit(chosen)

    def dtype(self):
        return self.type_box.currentText()

    def endian(self):
        return self.order.currentData()

    def width_bytes(self):
        return CODECS[self.dtype(), self.endian()].size

    def total(self):
        return (
            max(0, (len(self.doc.data) - self.origin) // self.width_bytes())
            if self.doc
            else 0
        )

    def offset(self, sample):
        return self.origin + sample * self.width_bytes()

    def cursor_offset(self):
        sample = self.cursor if self.cursor is not None else self.navigation_sample
        return self.offset(self.start if sample is None else sample)

    def _sync_buffers(self):
        key = (self.doc, self.origin, self.dtype(), self.endian())
        if key != self._data_key:
            self._data_key = key
            self._buffers.clear()
            self._blocks.clear()
            self._buffer_revision = None
        revision = self.doc.byte_revision
        if revision != self._buffer_revision:
            incremental = self._buffer_revision == revision - 1
            if incremental and self._same_source:
                self._blocks["working"] = self._blocks.get("original", {}).copy()
            working = self._blocks.get("working")
            if working:
                if incremental:
                    step = self.width_bytes() * _BLOCK
                    for start, end in self.doc.last_byte_ranges:
                        for block in range(
                            max(0, (start - self.origin) // step),
                            (end - self.origin + step - 1) // step,
                        ):
                            working.pop(block, None)
                else:
                    working.clear()
            self._buffers.pop("working", None)
            self._same_source = self.doc.original == self.doc.data
            self._buffer_revision = revision

    def values(self, which):
        self._sync_buffers()
        if self._same_source:
            which = "original"
        if which not in self._buffers:
            data = self.doc.data if which == "working" else self.doc.original
            self._buffers[which] = samples_from(
                data, self.origin, self.dtype(), self.endian()
            )
        return self._buffers[which]

    def sources(self):
        self._sync_buffers()
        mode = self.display.currentText()
        sources = []
        if mode == "Original" or (
            mode == "Working + original" and not self._same_source
        ):
            sources.append(("original", ORIGINAL))
        if mode != "Original":
            sources.append(("original" if self._same_source else "working", TRACE))
        return [
            (self.values(which), color, self._blocks.setdefault(which, {}))
            for which, color in sources
        ]

    def render_changed(self, *_):
        self.canvas.traces.clear()
        self._shapes_key = None
        self.update_selection(final=True)

    def encoding_changed(self, *_):
        first_byte = self.origin + self.start * self._window_width
        count = self.count or DEFAULT_VISIBLE_SAMPLES
        self.origin = 0
        self._buffers.clear()
        self.clear_selection()
        self.set_window(first_byte // self.width_bytes(), count)

    def set_window(self, start, count):
        self._window_width = self.width_bytes()
        self.count = min(self.total(), max(1, int(count)))
        self.start = max(0, min(self.total() - self.count, int(start)))
        maximum = self.total() - self.count
        ticks = min(maximum, 2_000_000_000)
        self.scroll.blockSignals(True)
        self.scroll.setRange(0, ticks)
        self.scroll.setPageStep(
            min(2_000_000_000, max(1, round(self.count * ticks / max(1, maximum))))
        )
        self.scroll.setValue(round(self.start * ticks / max(1, maximum)))
        self.scroll.blockSignals(False)
        self.canvas.update()
        self.windowChanged.emit()

    def center_on_address(self, address):
        if not self.total():
            return
        sample = max(0, min(self.total() - 1, (address - self.origin) // self.width_bytes()))
        self.navigation_sample = sample
        self.nav.setText(f"{self.offset(sample):X}")
        self.hover.setText(f"0x{self.offset(sample):X}")
        self.set_window(sample - self.count // 2, self.count)
        self.canvas.setFocus(Qt.FocusReason.MouseFocusReason)

    def scroll_to(self, tick):
        self.set_window(
            round(tick * (self.total() - self.count) / max(1, self.scroll.maximum())),
            self.count,
        )

    def fit_file(self):
        self.set_window(0, self.total())

    def reveal(self, sample):
        if not self.start <= sample < self.start + self.count:
            self.set_window(sample - self.count // 2, self.count)

    def zoom(self, factor, pivot=None):
        if not self.count:
            return
        if pivot is None:
            pivot = self.navigation_sample if self.navigation_sample is not None else self.cursor
            if pivot is None or not self.start <= pivot < self.start + self.count:
                pivot = self.start + self.count // 2
        fraction = (pivot - self.start) / max(1, self.count - 1)
        count = max(1, min(self.total(), round(self.count * factor)))
        self.set_window(round(pivot - fraction * (count - 1)), count)

    def zoom_selection(self):
        if self.anchor is not None:
            lo, hi = sorted((self.anchor, self.cursor))
            self.set_window(lo, hi - lo + 1)

    def show_selected_range(self):
        first, last = sorted((self.anchor, self.cursor))
        count = self.count or DEFAULT_VISIBLE_SAMPLES
        start = first if last - first + 1 >= count else (first + last - count + 1) // 2
        self.set_window(start, count)

    def go_to_address(self):
        try:
            off = int(self.nav.text().strip(), 16)
            if not self.total() or not self.origin <= off < self.offset(self.total()):
                raise ValueError()
        except ValueError:
            self.summary.setText(
                "Enter a hexadecimal offset within the complete samples in this file."
            )
            return
        sample = (off - self.origin) // self.width_bytes()
        self.navigation_sample = sample
        self.set_window(sample - self.count // 2, self.count)
        self.hover.setText(f"0x{self.offset(sample):X}")
        self.canvas.setFocus()

    def clear_selection(self):
        self.navigation_sample = None
        self.anchor = self.cursor = self.template = None
        self.pending = False
        self._shapes_key = None
        self.update_selection(final=True)

    def bounds(self):
        if self.anchor is None:
            return None
        lo, hi = sorted((self.anchor, self.cursor))
        return self.offset(lo), self.offset(hi + 1)

    def _template_matches(self):
        return (
            self.template is not None
            and self.bounds() == (self.template.offset, self.template.end)
            and (
                self.dtype() == self.template.dtype
                or (
                    self.dtype() == "u8"
                    and (self.template.end - self.template.offset) % self.template.width
                )
            )
            and self.endian() == self.template.endian
        )

    def update_selection(self, final):
        position = (self.anchor, self.cursor)
        if position != self._selection_position:
            self.navigation_sample = None
            self._selection_position = position
        columns = self.manual_columns.value()
        self.shapes.setVisible(not columns)
        self.manual_shape.setVisible(bool(columns))
        self.manual_shape.clear()
        self.align_end.hide()
        if self.anchor is None:
            self.first.clear()
            self.last.clear()
            self.shapes.clear()
            self.create.setEnabled(False)
            self.summary.setText(
                "Click a marked map to open it. Drag to select a range, or click two endpoints starting outside a map. Scroll to pan. Ctrl + / − zooms."
            )
            if columns:
                self.manual_shape.setText(f"{columns} columns")
        else:
            start, end = self.bounds()
            count = (end - start) // self.width_bytes()
            self.first.setText(f"0x{self.offset(self.anchor):X}")
            self.last.setText(f"0x{self.offset(self.cursor):X}")
            suffix = "   ·   Click the last sample to finish." if self.pending else ""
            self.summary.setText(
                f"0x{start:X}–0x{end - 1:X}   ·   {count:,} samples   ·   {end - start:,} bytes"
                + suffix
            )
            if columns:
                rows, remainder = divmod(count, columns)
                self.create.setEnabled(final and not self.pending and not remainder)
                if remainder:
                    self.manual_shape.setText(f"{rows} full rows + {remainder}/{columns}")
                    if final and not self.pending:
                        reason = f"The last row has {remainder} of {columns} samples."
                        target = self._whole_row_end(columns)
                        if target is not None:
                            extending = abs(target - self.anchor) > abs(self.cursor - self.anchor)
                            action = "Extend" if extending else "Trim"
                            self.align_end.setText(f"{action} end to 0x{self.offset(target):X}")
                            self.align_end.show()
                        else:
                            reason += " Move the first sample or reduce the column count to fit a row."
                        self.summary.setText(self.summary.text() + "   ·   " + reason)
                else:
                    self.manual_shape.setText(f"{rows} × {columns}")
            elif final:
                # Picking a complete candidate also carries its verified metadata.
                if self.template is None:
                    hits = [
                        m
                        for m in self.candidates_in(start, end)
                        if m.offset == start
                        and m.end == end
                        and m.endian == self.endian()
                        and m.dtype == self.dtype()
                    ]
                    if len(hits) == 1:
                        self.template = hits[0]
                which = (
                    "original"
                    if self.display.currentText() == "Original"
                    else "working"
                )
                key = (
                    start,
                    end,
                    self.dtype(),
                    self.endian(),
                    which,
                    id(self.template),
                )
                if key != self._shapes_key:
                    self._shapes_key = key
                    self.shapes.clear()
                    choices = shape_choices(
                        self.values(which), min(self.anchor, self.cursor), count
                    )
                    if self._template_matches():
                        m = self.template
                        self.shapes.addItem(
                            f"{m.rows} × {m.cols}  ·  map layout", "template"
                        )
                    for r, c in choices:
                        self.shapes.addItem(f"{r} × {c}", (r, c))
                self.create.setEnabled(not self.pending)
            else:
                self.create.setEnabled(False)
        self.canvas.update()
        self.selectionChanged.emit()

    def apply_addresses(self):
        try:
            a, b = (int(field.text().strip(), 16) for field in (self.first, self.last))
            width = self.width_bytes()
            if (
                not self.doc
                or min(a, b) < 0
                or max(a, b) + width > len(self.doc.data)
                or (a - b) % width
            ):
                raise ValueError()
        except ValueError:
            self.summary.setText(
                "Enter two in-file sample starts with the same alignment at the selected width."
            )
            return
        self.origin = a % width
        self.anchor = (a - self.origin) // width
        self.cursor = (b - self.origin) // width
        self.pending = False
        self.template = None
        self.update_selection(final=True)
        self.show_selected_range()

    def focus_map(self, m):
        if self.doc is None:
            return
        m.validate(len(self.doc.data))
        self._reset_columns()
        self.type_box.blockSignals(True)
        self.order.blockSignals(True)
        self.type_box.setCurrentText(m.dtype)
        self.order.setCurrentIndex(self.order.findData(m.endian))
        self.type_box.blockSignals(False)
        self.order.blockSignals(False)
        width = m.width
        # Arbitrary row padding can end in a partial typed sample. Byte mode shows
        # that exact span; keep its original, independently typed definition.
        if (m.end - m.offset) % width:
            self.type_box.blockSignals(True)
            self.type_box.setCurrentText("u8")
            self.type_box.blockSignals(False)
            width = 1
        self.origin = m.offset % width
        self.anchor = (m.offset - self.origin) // width
        self.cursor = (m.end - width - self.origin) // width
        self.template = m
        self.pending = False
        self._shapes_key = None
        self.update_selection(final=True)
        self.show_selected_range()

    def definition(self):
        if self.anchor is None or self.pending or self.canvas.press is not None:
            return None
        self.update_selection(final=True)
        if cols := self.manual_columns.value():
            rows, partial = divmod(abs(self.anchor - self.cursor) + 1, cols)
            if partial:
                return None
            if self._template_matches() and (rows, cols) == (self.template.rows, self.template.cols):
                return self.template
            start = self.bounds()[0]
            return MapDef(f"Map 0x{start:X}", start, rows, cols, self.dtype(), self.endian())
        if self.shapes.currentData() == "template":
            return self.template
        start = self.bounds()[0]
        rows, cols = self.shapes.currentData()
        return MapDef(
            f"Map 0x{start:X}", start, rows, cols, self.dtype(), self.endian()
        )

    def refresh(self):
        if self.isVisible():
            self.update_selection(final=True)
        else:
            self.canvas.update()
