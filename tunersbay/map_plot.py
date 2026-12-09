"""QPainter curves and rotatable surfaces, using physical axis coordinates."""

import math

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QWidget

from .maps import display_value
from .plot_colors import (
    BG,
    GRID,
    INK,
    MUTED,
    ORIGINAL,
    SURFACE_EDGE,
    TRACE,
    surface_color,
)
from .plot_input import native_scroll, wheel_pixels, zoom_step


def _indices(count, limit):
    if count <= limit:
        return range(count)
    return [round(i * (count - 1) / (limit - 1)) for i in range(limit)]


def _bounds(values):
    finite = [v for v in values if math.isfinite(v)]
    if not finite:
        return 0.0, 1.0
    return min(finite), max(finite)


def _ratio(value, bounds):
    low, high = bounds
    if low == high or not math.isfinite(value):
        return 0.5
    # Rescale ranges spanning the whole IEEE floating point interval.
    if not math.isfinite(high - low):
        return (value * 0.5 - low * 0.5) / (high * 0.5 - low * 0.5)
    return (value - low) / (high - low)


def _tick(low, high, frac):
    return float(low) * (1 - frac) + float(high) * frac


class MapPlot(QWidget):
    def __init__(self, surface=False, parent=None):
        super().__init__(parent)
        self.surface = surface
        self.definition = None
        self.image = self.original = None
        self.slice_index = 0
        self.zoom = 1.0
        self.pan_offset = QPointF()
        self.angle = -42
        self.elevation = 28
        self.drag_origin = None
        self.mesh = None
        self.layer = None
        self.layer_key = None
        self.marker_position = None
        self.selected = (0, 0)
        self.setMinimumSize(250, 175)
        self.setAccessibleName("Map surface" if surface else "Map curve")
        if surface:
            self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
            self.setToolTip(
                "Drag to rotate, scroll to pan, Ctrl + / − to zoom. Double-click to reset."
            )

    def set_map(self, definition, image, original):
        if definition != self.definition:
            self.pan_offset = QPointF()
        self.definition, self.image, self.original = definition, image, original
        self.slice_index = 0
        self.selected = (0, 0)
        self.invalidate()

    def invalidate(self):
        self.mesh = None
        self.layer = self.layer_key = self.marker_position = None
        self.update()

    def select_cell(self, row, col):
        self.selected = (row, col)
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        try:
            if self.definition is None:
                p.fillRect(self.rect(), BG)
                return
            d = self.definition
            surface = self.surface and min(d.rows, d.cols) > 1
            ratio = self.devicePixelRatioF()
            view = (
                (
                    self.angle,
                    self.elevation,
                    self.zoom,
                    self.pan_offset.x(),
                    self.pan_offset.y(),
                )
                if surface
                else self.slice_index
            )
            key = (self.size(), ratio, self.font().key(), view)
            if self.layer_key != key:
                layer = QPixmap(self.size() * ratio)
                layer.setDevicePixelRatio(ratio)
                layer.fill(BG)
                graph = QPainter(layer)
                try:
                    graph.setFont(self.font())
                    graph.setRenderHint(QPainter.RenderHint.Antialiasing)
                    self.marker_position = (
                        self._surface(graph) if surface else self._curve(graph)
                    )
                finally:
                    graph.end()
                self.layer, self.layer_key = layer, key
            p.drawPixmap(0, 0, self.layer)
            row, col = self.selected
            if not surface and d.cols != 1 and row != self.slice_index:
                return
            vertical = d.cols == 1 and d.rows > 1
            coords = (
                d.x.value(self.image, col) if surface or not vertical else 0,
                d.y.value(self.image, row) if surface or vertical else 0,
                d.value(self.image, row, col),
            )
            if not all(map(math.isfinite, coords)):
                return
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            p.setPen(QPen(INK, 1.8))
            p.setBrush(BG if surface else TRACE)
            p.drawEllipse(self.marker_position(*coords), 4, 4)
        finally:
            p.end()

    def _curve(self, p):
        d = self.definition
        vertical = d.cols == 1 and d.rows > 1
        axis = d.y if vertical else d.x
        n = d.rows if vertical else d.cols
        inds = list(_indices(n, max(2, self.width() * 2)))
        xs = [axis.value(self.image, i) for i in inds]
        original_xs = (
            [axis.value(self.original, i) for i in inds]
            if self.original is not None
            else []
        )

        def trace(image):
            return [
                d.value(image, i, 0)
                if vertical
                else d.value(image, self.slice_index, i)
                for i in inds
            ]

        ys = trace(self.image)
        orig = trace(self.original) if self.original is not None else []
        xlim, ylim = _bounds(xs + original_xs), _bounds(ys + orig)
        graph = QRectF(76, 35, max(10, self.width() - 112), max(10, self.height() - 95))
        p.setPen(MUTED)
        p.drawText(12, 21, d.unit or "Value")
        for tick in range(5):
            frac = tick / 4
            x, y = (
                graph.left() + frac * graph.width(),
                graph.bottom() - frac * graph.height(),
            )
            p.setPen(GRID)
            p.drawLine(QPointF(x, graph.top()), QPointF(x, graph.bottom()))
            p.drawLine(QPointF(graph.left(), y), QPointF(graph.right(), y))
            p.setPen(MUTED)
            p.drawText(
                QRectF(1, y - 11, 68, 22),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                format(_tick(*ylim, frac), ".5g"),
            )
            p.drawText(
                QRectF(x - 41, graph.bottom() + 2, 82, 20),
                Qt.AlignmentFlag.AlignCenter,
                format(_tick(*xlim, frac), ".5g"),
            )
        axis_label = axis.label or ("Y index" if vertical else "X index")
        p.drawText(
            QRectF(graph.left(), graph.bottom() + 25, graph.width(), 22),
            Qt.AlignmentFlag.AlignCenter,
            axis_label,
        )

        def line(xx, yy, color, dashed):
            path = QPainterPath()
            # A wide antialiased stroke on thousands of crossed segments can
            # spend hundreds of milliseconds in Qt's path stroker.
            dense = len(xx) > graph.width()
            p.setRenderHint(QPainter.RenderHint.Antialiasing, not dense)
            pen = QPen(color, 0 if dense else 1.7)
            if dashed:
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            start = True
            for x, y in zip(xx, yy):
                if not math.isfinite(x) or not math.isfinite(y):
                    start = True
                    continue
                point = QPointF(
                    graph.left() + _ratio(x, xlim) * graph.width(),
                    graph.bottom() - _ratio(y, ylim) * graph.height(),
                )
                if start:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
                if len(xx) <= 42 and not dashed:
                    p.drawEllipse(point, 2.5, 2.5)
                start = False
            p.drawPath(path)

        if orig and (orig != ys or original_xs != xs):
            line(original_xs, orig, ORIGINAL, True)
            p.setPen(ORIGINAL)
            p.drawText(
                QRectF(graph.left(), 7, graph.width(), 20),
                Qt.AlignmentFlag.AlignRight,
                "Original · dashed",
            )
        line(xs, ys, TRACE, False)
        return lambda x, y, z: QPointF(
            graph.left() + _ratio(y if vertical else x, xlim) * graph.width(),
            graph.bottom() - _ratio(z, ylim) * graph.height(),
        )

    def _read_mesh(self):
        d = self.definition
        columns, rows = list(_indices(d.cols, 35)), list(_indices(d.rows, 35))
        xs = [d.x.value(self.image, i) for i in columns]
        ys = [d.y.value(self.image, j) for j in rows]
        zs = [[d.value(self.image, j, i) for i in columns] for j in rows]
        xlim, ylim, zlim = (
            _bounds(xs),
            _bounds(ys),
            _bounds(z for row in zs for z in row),
        )
        vertices = []
        for j, y in enumerate(ys):
            for i, x in enumerate(xs):
                z = zs[j][i]
                vertex = (
                    (_ratio(x, xlim), _ratio(y, ylim), _ratio(z, zlim))
                    if all(map(math.isfinite, (x, y, z)))
                    else None
                )
                vertices.append(vertex)
        faces = []
        for j in range(len(rows) - 1):
            for i in range(len(columns) - 1):
                start = j * len(columns) + i
                indices = (
                    start,
                    start + 1,
                    start + len(columns) + 1,
                    start + len(columns),
                )
                if all(vertices[k] is not None for k in indices):
                    shade = sum(vertices[k][2] for k in indices) / 4
                    faces.append((indices, surface_color(shade)))
        return len(rows), len(columns), (xlim, ylim, zlim), vertices, faces

    def _surface(self, p):
        d = self.definition
        if self.mesh is None:
            self.mesh = self._read_mesh()
        rows, columns, (xlim, ylim, zlim), vertices, faces = self.mesh
        if len(faces) > 500:
            p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        a, e = math.radians(self.angle), math.radians(self.elevation)
        ca, sa, ce, se = math.cos(a), math.sin(a), math.cos(e), math.sin(e)

        def project(x, y, z):
            x, y, z = x - 0.5, y - 0.5, (z - 0.5) * 0.68
            depth = x * sa + y * ca
            return (x * ca - y * sa, depth * se - z * ce, depth * ce + z * se)

        projected = [
            project(*v) if v is not None else (0.0, 0.0, 0.0) for v in vertices
        ]
        ground = [project(x, y, 0) for x in (0, 1) for y in (0, 1)]
        x0, x1 = _bounds(v[0] for v in projected + ground)
        y0, y1 = _bounds(v[1] for v in projected + ground)
        scale = min(
            max(50, self.width() - 150) / (x1 - x0 or 1),
            max(50, self.height() - 65) / (y1 - y0 or 1),
        )
        scale *= self.zoom
        origin_x = self.width() * 0.5 + self.pan_offset.x() - scale * (x0 + x1) * 0.5
        origin_y = self.height() * 0.5 + self.pan_offset.y() - scale * (y0 + y1) * 0.5

        def screen(u, v):
            return QPointF(origin_x + scale * u, origin_y + scale * v)

        def point(x, y, z):
            u, v, depth = project(x, y, z)
            return screen(u, v), depth

        def pos(x, y, z):
            return point(x, y, z)[0]

        p.setPen(QPen(GRID, 1))
        for tick in range(6):
            f = tick / 5
            p.drawLine(pos(f, 0, 0), pos(f, 1, 0))
            p.drawLine(pos(0, f, 0), pos(1, f, 0))
        screen_points = [screen(u, v) for u, v, depth in projected]
        p.setPen(QPen(SURFACE_EDGE, 0.7))
        for indices, color in sorted(
            faces, key=lambda face: sum(projected[i][2] for i in face[0])
        ):
            p.setBrush(color)
            p.drawPolygon(QPolygonF([screen_points[i] for i in indices]))
        p.setPen(INK)
        near_x = int(sa >= 0)
        near_y = int(ca >= 0)
        for label, pnt in (
            (d.x.label or "X", pos(0.55, near_y, 0)),
            (d.y.label or "Y", pos(near_x, 0.45, 0)),
        ):
            text_width = p.fontMetrics().horizontalAdvance(label)
            anchor_x = pnt.x() if pnt.x() > self.width() * 0.5 else pnt.x() - text_width
            p.drawText(
                QPointF(
                    max(4, min(self.width() - text_width - 4, anchor_x)), pnt.y() + 18
                ),
                label,
            )
        p.setPen(MUTED)
        p.drawText(
            13,
            22,
            f"{d.unit or 'Value'}   {display_value(zlim[0])} … {display_value(zlim[1])}",
        )
        if rows < d.rows or columns < d.cols:
            p.drawText(
                13, self.height() - 10, f"Surface sampled at {rows} × {columns} points"
            )
        return lambda x, y, z: pos(_ratio(x, xlim), _ratio(y, ylim), _ratio(z, zlim))

    def mousePressEvent(self, event):
        if self.surface and event.button() == Qt.MouseButton.LeftButton:
            self.drag_origin = event.position()

    def mouseMoveEvent(self, event):
        if self.drag_origin is not None:
            delta = event.position() - self.drag_origin
            self.angle = (self.angle + delta.x() * 0.5) % 360
            self.elevation = max(4, min(85, self.elevation + delta.y() * 0.4))
            self.drag_origin = event.position()
            self.update()

    def mouseReleaseEvent(self, event):
        self.drag_origin = None

    def has_surface(self):
        return (
            self.surface
            and self.definition is not None
            and min(self.definition.rows, self.definition.cols) > 1
        )

    def scroll_pixels(self, delta):
        if delta.isNull():
            return
        # Keep a visible part of the projection recoverable after a long touchpad scroll.
        limit_x, limit_y = self.width() * self.zoom / 2, self.height() * self.zoom / 2
        position = self.pan_offset + delta
        self.pan_offset = QPointF(
            max(-limit_x, min(limit_x, position.x())),
            max(-limit_y, min(limit_y, position.y())),
        )
        self.update()

    def event(self, event):
        if (
            event.type() == QEvent.Type.NativeGesture
            and self.has_surface()
            and native_scroll(event, self.scroll_pixels)
        ):
            return True
        return super().event(event)

    def wheelEvent(self, event):
        if not self.has_surface():
            super().wheelEvent(event)
            return
        delta = wheel_pixels(self, event)
        if not delta.x() and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            delta = QPointF(delta.y(), 0)
        self.scroll_pixels(delta)
        event.accept()

    def zoom_from_key(self, event):
        step = zoom_step(event)
        if not step or not self.has_surface():
            return False
        previous = self.zoom
        self.zoom = max(0.5, min(4.0, previous * (1.15**step)))
        self.pan_offset *= self.zoom / previous
        self.update()
        event.accept()
        return True

    def keyPressEvent(self, event):
        if not self.zoom_from_key(event):
            super().keyPressEvent(event)

    def mouseDoubleClickEvent(self, event):
        self.angle, self.elevation, self.zoom = -42, 28, 1.0
        self.pan_offset = QPointF()
        self.update()
