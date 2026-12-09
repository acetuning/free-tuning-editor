"""Native model/view candidate gallery with lazy binary-backed map thumbnails."""

from __future__ import annotations

import math
import re
from collections import Counter, OrderedDict
from itertools import pairwise
from time import perf_counter

from PySide6.QtCore import (
    QAbstractListModel,
    QEvent,
    QModelIndex,
    QPoint,
    QPointF,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import (
    QPainter,
    QPainterPath,
    QPalette,
    QPen,
    QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionButton,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .map_plot import MapPlot, _bounds, _indices, _ratio
from .map_ui import MapTable, MapTableView
from .plot_colors import BG, GRID, SURFACE_EDGE, TRACE, surface_color

CARD_SIZE = QSize(174, 123)


def geometry(definition):
    return definition.offset, definition.rows, definition.cols


def shape(definition):
    if definition.rows == definition.cols == 1:
        return "Scalars"
    return "Curves" if min(definition.rows, definition.cols) == 1 else "Surfaces"


def thumbnail(definition, image, ratio=1.0):
    """Sample actual physical cell values at display resolution, preserving axis order."""
    width, height = 152, 64
    pixmap = QPixmap(math.ceil(width * ratio), math.ceil(height * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(BG)
    p = QPainter(pixmap)
    try:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if min(definition.rows, definition.cols) == 1:
            vertical = definition.cols == 1
            count = max(definition.cols, definition.rows)
            positions = list(_indices(count, width))
            raw = [
                definition.value(image, i, 0)
                if vertical
                else definition.value(image, 0, i)
                for i in positions
            ]
            limits = _bounds(raw)
            p.setPen(GRID)
            for y in (16, 32, 48):
                p.drawLine(4, y, width - 4, y)
            path = QPainterPath()
            start = True
            for i, z in zip(positions, raw):
                if not math.isfinite(z):
                    start = True
                    continue
                x = (width / 2) if count == 1 else 5 + i * (width - 10) / (count - 1)
                point = QPointF(x, 6 + (1 - _ratio(z, limits)) * (height - 12))
                if start:
                    path.moveTo(point)
                else:
                    path.lineTo(point)
                if count <= 12:
                    p.setPen(Qt.PenStyle.NoPen)
                    p.setBrush(TRACE)
                    p.drawEllipse(point, 2, 2)
                start = False
            p.setPen(QPen(TRACE, 1.5))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawPath(path)
            return pixmap

        columns = list(_indices(definition.cols, 14))
        rows = list(_indices(definition.rows, 9))
        zs = [[definition.value(image, r, c) for c in columns] for r in rows]
        limits = _bounds(v for line in zs for v in line)
        mesh = []
        for r, line in zip(rows, zs):
            y = r / (definition.rows - 1)
            points = []
            for c, value in zip(columns, line):
                x = c / (definition.cols - 1)
                z = _ratio(value, limits)
                point = QPointF(5 + x * 105 + y * 36, 49 - y * 18 + x * 5 - z * 25)
                points.append((point, z) if math.isfinite(value) else None)
            mesh.append(points)
        p.setPen(QPen(SURFACE_EDGE, 0.45))
        for upper, lower in pairwise(reversed(mesh)):
            for i in range(len(columns) - 1):
                vertices = (upper[i], upper[i + 1], lower[i + 1], lower[i])
                if all(vertices):
                    level = sum(v[1] for v in vertices) / 4
                    p.setBrush(surface_color(level))
                    p.drawPolygon(QPolygonF([v[0] for v in vertices]))
        return pixmap
    finally:
        p.end()


class CandidateCards(QAbstractListModel):
    def __init__(self, parent):
        super().__init__(parent)
        self.image = None
        self.hits = []
        self.visible = []
        self.existing = {}
        self.checked = set()
        self.cache = OrderedDict()

    def rowCount(self, parent=None):
        return 0 if parent is not None and parent.isValid() else len(self.visible)

    def effective(self, hit):
        return self.existing.get(geometry(hit.definition), hit.definition)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        hit = self.hits[self.visible[index.row()]]
        item = self.effective(hit)
        if role == Qt.ItemDataRole.DisplayRole:
            return item.name
        if role == Qt.ItemDataRole.ToolTipRole:
            return f"{item.name} · 0x{item.offset:X} · {item.rows} × {item.cols}\n{hit.reason}"
        if (
            role == Qt.ItemDataRole.CheckStateRole
            and geometry(item) not in self.existing
        ):
            return (
                Qt.CheckState.Checked
                if geometry(item) in self.checked
                else Qt.CheckState.Unchecked
            )
        return None

    def flags(self, index):
        flags = super().flags(index)
        if index.isValid() and index.data(Qt.ItemDataRole.CheckStateRole) is not None:
            flags |= Qt.ItemFlag.ItemIsUserCheckable
        return flags

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if not index.isValid() or role != Qt.ItemDataRole.CheckStateRole:
            return False
        key = geometry(self.hits[self.visible[index.row()]].definition)
        if key in self.existing:
            return False
        if Qt.CheckState(value) == Qt.CheckState.Checked:
            self.checked.add(key)
        else:
            self.checked.discard(key)
        self.dataChanged.emit(index, index, [role])
        return True

    def filter(self, text, group, minimum_score=0):
        query = text.casefold().strip().replace("×", "x")
        query = re.sub(r"(?<=\d)\s*x\s*(?=\d)", "x", query)
        self.beginResetModel()
        self.visible = []
        for i, hit in enumerate(self.hits):
            item = self.effective(hit)
            if minimum_score and (hit.score is None or hit.score < minimum_score):
                continue
            if isinstance(group, tuple) and group != (item.rows, item.cols):
                continue
            if isinstance(group, str) and group != shape(item):
                continue
            if query:
                terms = f"{item.name} 0x{item.offset:X} {item.rows}x{item.cols} {item.dtype} {item.endian} {item.unit} {getattr(hit, 'layout', '')} {hit.reason}".casefold()
                if not all(word in terms for word in query.split()):
                    continue
            self.visible.append(i)
        self.endResetModel()

    def chart(self, item):
        key = geometry(item)
        ratio = self.parent().devicePixelRatioF()
        if key not in self.cache or self.cache[key].devicePixelRatioF() != ratio:
            self.cache[key] = thumbnail(item, self.image, ratio)
            if len(self.cache) > 160:
                self.cache.popitem(last=False)
        self.cache.move_to_end(key)
        return self.cache[key]


class CardDelegate(QStyledItemDelegate):
    def __init__(self, view):
        super().__init__(view)
        self.view = view
        self.pending = {}
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self._render_visible)
        view.model().modelAboutToBeReset.connect(self.pending.clear)

    def _render_visible(self):
        if not self.view.isVisible():
            self.pending.clear()
            return
        model = self.view.model()
        viewport = self.view.viewport()
        deadline = perf_counter() + 0.004
        while self.pending and perf_counter() < deadline:
            row, key = self.pending.popitem()
            index = model.index(row, 0)
            rect = self.view.visualRect(index)
            if not index.isValid() or not viewport.rect().intersects(rect):
                continue
            item = model.effective(model.hits[model.visible[row]])
            if geometry(item) == key:
                model.chart(item)
                viewport.update(rect)
        if self.pending:
            self.timer.start(1)

    def sizeHint(self, option, index):
        return CARD_SIZE

    @staticmethod
    def check_rect(rect):
        return QRect(rect.right() - 23, rect.top() + 7, 16, 16)

    def editorEvent(self, event, model, option, index):
        kind = event.type()
        if kind in (QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick):
            target = self.check_rect(option.rect).adjusted(-3, -3, 3, 3)
            if event.button() != Qt.MouseButton.LeftButton or not target.contains(
                event.position().toPoint()
            ):
                return False
            if kind == QEvent.Type.MouseButtonDblClick:
                return True
        elif kind != QEvent.Type.KeyPress or event.key() != Qt.Key.Key_Space:
            return False
        state = index.data(Qt.ItemDataRole.CheckStateRole)
        if state is None:
            return False
        toggle = (
            Qt.CheckState.Unchecked
            if state == Qt.CheckState.Checked
            else Qt.CheckState.Checked
        )
        return model.setData(index, toggle, Qt.ItemDataRole.CheckStateRole)

    def paint(self, painter, option, index):
        model = index.model()
        hit = model.hits[model.visible[index.row()]]
        item = model.effective(hit)
        palette = option.palette
        r = option.rect.adjusted(3, 3, -3, -3)
        p = painter
        p.save()
        try:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            current = bool(option.state & QStyle.StateFlag.State_Selected)
            border = palette.color(
                QPalette.ColorRole.Highlight if current else QPalette.ColorRole.Mid
            )
            p.setPen(QPen(border, 2 if current else 1))
            p.setBrush(palette.color(QPalette.ColorRole.AlternateBase))
            p.drawRect(r)
            text_rect = r.adjusted(7, 2, -27, 0)
            text_rect.setHeight(21)
            p.setPen(palette.color(QPalette.ColorRole.Text))
            name = option.fontMetrics.elidedText(
                item.name, Qt.TextElideMode.ElideRight, text_rect.width()
            )
            p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, name)
            check = index.data(Qt.ItemDataRole.CheckStateRole)
            if check is not None:
                cb = QStyleOptionButton()
                cb.rect = self.check_rect(option.rect)
                cb.palette = palette
                cb.state = QStyle.StateFlag.State_Enabled | (
                    QStyle.StateFlag.State_On
                    if check == Qt.CheckState.Checked
                    else QStyle.StateFlag.State_Off
                )
                option.widget.style().drawControl(
                    QStyle.ControlElement.CE_CheckBox, cb, p, option.widget
                )
            plot_rect = QRect(r.left() + 6, r.top() + 26, r.width() - 12, 64)
            key = geometry(item)
            chart = model.cache.get(key)
            if (
                chart is not None
                and chart.devicePixelRatioF() == self.view.devicePixelRatioF()
            ):
                model.cache.move_to_end(key)
                p.drawPixmap(plot_rect, chart)
            else:
                p.fillRect(plot_rect, BG)
                self.pending[index.row()] = key
                if not self.timer.isActive():
                    self.timer.start(0)
            text_rect = r.adjusted(7, 91, -7, -3)
            p.setPen(palette.color(QPalette.ColorRole.Text))
            status = "In project" if check is None else "Defined"
            if check is not None and hit.score is not None:
                status = f"Score {hit.score:.0%}"
            detail = f"{item.rows} × {item.cols} · {status}"
            p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter, detail)
        finally:
            p.restore()


class CandidateGallery(QWidget):
    addRequested = Signal()
    locateRequested = Signal(object)
    openRequested = Signal(object)

    def __init__(self, image=None, parent=None):
        super().__init__(parent)
        self.model = CandidateCards(self)
        self.model.image = image
        self._adding = None
        self._checkable_shown = False
        self.query = QLineEdit(
            placeholderText="Name, address, dimensions or detection method"
        )
        self.query.setClearButtonEnabled(True)
        self.shapes = QComboBox()
        self.shapes.setAccessibleName("Filter by shape")
        self.min_score = QComboBox()
        self.min_score.setAccessibleName("Minimum detection score")
        self.min_score.addItem("Any score", 0.0)
        for percent in (50, 70, 85, 95):
            self.min_score.addItem(f"Score ≥ {percent}%", percent / 100)
        self.count = QLabel()
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.query, 1)
        toolbar.addWidget(self.shapes)
        toolbar.addWidget(self.min_score)
        toolbar.addWidget(self.count)

        self.list = QListView()
        self.list.setAccessibleName("Potential map gallery")
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setUniformItemSizes(True)
        self.list.setGridSize(CARD_SIZE)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.list.setModel(self.model)
        self.list.setItemDelegate(CardDelegate(self.list))

        self.plot = MapPlot(surface=True)
        self.table_model = MapTable(self)
        self.table = MapTableView()
        self.table.setModel(self.table_model)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setDefaultSectionSize(72)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.plot, "Graph")
        self.tabs.addTab(self.table, "Values")
        self.name = QLabel()
        self.name.setWordWrap(True)
        font = self.name.font()
        font.setBold(True)
        self.name.setFont(font)
        self.meta = QLabel()
        self.meta.setWordWrap(True)
        self.reason = QLabel()
        self.reason.setWordWrap(True)
        for label in (self.name, self.meta, self.reason):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.locate = QPushButton("Show in binary 2D")
        self.open_map = QPushButton("Open map")
        actions = QHBoxLayout()
        actions.addWidget(self.locate)
        actions.addWidget(self.open_map)
        actions.addStretch()
        details = QWidget()
        right = QVBoxLayout(details)
        right.setContentsMargins(5, 0, 0, 0)
        right.addWidget(self.name)
        right.addWidget(self.meta)
        right.addWidget(self.tabs, 1)
        right.addWidget(self.reason)
        right.addLayout(actions)
        self.split = QSplitter()
        self.split.addWidget(self.list)
        self.split.addWidget(details)
        self.split.setChildrenCollapsible(False)
        self.split.setSizes([570, 360])
        self.split.setStretchFactor(0, 3)
        self.split.setStretchFactor(1, 2)

        self.empty = QLabel()
        self.empty.setTextFormat(Qt.TextFormat.PlainText)
        self.empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty.setWordWrap(True)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.empty)
        self.pages.addWidget(self.split)
        self.check_shown = QPushButton("Select shown")
        self.clear = QPushButton("Clear selection")
        self.selection_count = QLabel()
        self.add = QPushButton("Add map")
        footer = QHBoxLayout()
        footer.addWidget(self.check_shown)
        footer.addWidget(self.clear)
        footer.addWidget(self.selection_count)
        footer.addStretch()
        footer.addWidget(self.add)
        layout = QVBoxLayout(self)
        layout.addLayout(toolbar)
        layout.addWidget(self.pages, 1)
        layout.addLayout(footer)
        self.query.textChanged.connect(self._filter)
        self.min_score.currentIndexChanged.connect(self._filter)
        self.shapes.currentIndexChanged.connect(self._filter)
        self.model.dataChanged.connect(self._buttons)
        self.list.selectionModel().currentChanged.connect(self._preview)
        self.list.doubleClicked.connect(self._activate)
        self.add.clicked.connect(lambda: self._emit_add(self.selected_definitions()))
        self.open_map.clicked.connect(
            lambda: self.openRequested.emit(self.current_definition())
        )
        self.locate.clicked.connect(
            lambda: self.locateRequested.emit(self.current_definition())
        )
        self.check_shown.clicked.connect(lambda: self._check(True))
        self.clear.clicked.connect(lambda: self._check(False))
        self.set_scanning()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = (
            Qt.Orientation.Vertical if self.width() < 630 else Qt.Orientation.Horizontal
        )
        if self.split.orientation() != direction:
            self.split.setOrientation(direction)
            self.split.setSizes(
                [320, 290] if direction == Qt.Orientation.Vertical else [570, 360]
            )

    def set_image(self, image):
        self.model.image = image
        self.model.existing = {}
        self.query.blockSignals(True)
        self.query.clear()
        self.query.blockSignals(False)
        self.min_score.blockSignals(True)
        self.min_score.setCurrentIndex(0)
        self.min_score.blockSignals(False)
        self.set_scanning()

    def set_scanning(self, message="Looking for potential maps…"):
        self._state_message = message
        self._replace([])

    def set_error(self, message):
        self._state_message = str(message)
        self._replace([])

    def set_candidates(self, hits):
        self._state_message = "No potential maps found in this range."
        self._replace(list(hits))

    def _replace(self, hits):
        state = self._view_state()
        self.model.beginResetModel()
        self.model.hits = hits
        self.model.visible = []
        self.model.cache.clear()
        self.model.checked.intersection_update(geometry(hit.definition) for hit in hits)
        self.model.endResetModel()
        counts = Counter((hit.definition.rows, hit.definition.cols) for hit in hits)
        kinds = Counter(shape(hit.definition) for hit in hits)
        previous = self.shapes.currentData()
        self.shapes.blockSignals(True)
        self.shapes.clear()
        self.shapes.addItem("All shapes")
        for kind in ("Surfaces", "Curves", "Scalars"):
            if kinds[kind]:
                self.shapes.addItem(f"{kind} ({kinds[kind]})", kind)
        for dims, count in sorted(counts.items()):
            self.shapes.addItem(f"{dims[0]} × {dims[1]} ({count})", dims)
        for index in range(self.shapes.count()):
            if self.shapes.itemData(index) == previous:
                self.shapes.setCurrentIndex(index)
                break
        self.shapes.blockSignals(False)
        self._filter(state=state)

    def set_existing(self, definitions):
        state = self._view_state()
        existing = {}
        for d in definitions:
            existing.setdefault(geometry(d), d)
        self.model.existing = existing
        self.model.cache.clear()
        self.model.checked.difference_update(existing)
        self._filter(state=state)

    def refresh_image(self):
        """Refresh sampled thumbnails and the active preview after edits or undo."""
        self.model.cache.clear()
        self.list.viewport().update()
        self._preview(self.list.currentIndex())

    def _view_state(self):
        def key(index):
            if not index.isValid():
                return None
            return geometry(self.model.hits[self.model.visible[index.row()]].definition)

        anchor = self.list.indexAt(QPoint(8, 2))
        return (
            key(self.list.currentIndex()),
            key(anchor),
            self.list.visualRect(anchor).top(),
        )

    def _filter(self, *_, state=None):
        current, anchor, top = state if state is not None else self._view_state()
        self.model.filter(
            self.query.text(), self.shapes.currentData(), self.min_score.currentData()
        )
        visible = self.model.visible
        self._checkable_shown = any(
            geometry(self.model.hits[i].definition) not in self.model.existing
            for i in visible
        )
        self.pages.setCurrentWidget(self.split if visible else self.empty)
        self.empty.setText(
            "No matching maps." if self.model.hits else self._state_message
        )
        self.count.setText(
            f"{len(visible)} / {len(self.model.hits)}" if self.model.hits else ""
        )
        if visible:
            positions = {
                geometry(self.model.hits[i].definition): n
                for n, i in enumerate(visible)
            }
            self.list.setCurrentIndex(self.model.index(positions.get(current, 0), 0))
            if state is not None and anchor in positions:
                target = self.model.index(positions[anchor], 0)
                self.list.scrollTo(target, QAbstractItemView.ScrollHint.PositionAtTop)
                bar = self.list.verticalScrollBar()
                bar.setValue(bar.value() + self.list.visualRect(target).top() - top)
        else:
            self._preview(QModelIndex())
        self._buttons()

    def current_definition(self):
        index = self.list.currentIndex()
        if index.isValid() and index.row() < len(self.model.visible):
            return self.model.effective(
                self.model.hits[self.model.visible[index.row()]]
            )
        return None

    def selected_definitions(self):
        if self._adding is not None:
            return list(self._adding)
        checked = self.model.checked
        if checked:
            return [
                hit.definition
                for hit in self.model.hits
                if geometry(hit.definition) in checked
            ]
        current = self.current_definition()
        return (
            [current]
            if current is not None and geometry(current) not in self.model.existing
            else []
        )

    def _emit_add(self, definitions):
        if definitions:
            self._adding = definitions
            try:
                self.addRequested.emit()
            finally:
                self._adding = None

    def _activate(self, index):
        self.list.setCurrentIndex(index)
        item = self.current_definition()
        if item is not None:
            if geometry(item) in self.model.existing:
                self.openRequested.emit(item)
            else:
                self._emit_add([item])

    def _preview(self, index, *_):
        item = self.current_definition() if index.isValid() else None
        self.plot.set_map(item, self.model.image, None)
        self.table_model.assign(item, self.model.image, None)
        self.locate.setEnabled(item is not None)
        self.open_map.setVisible(
            item is not None and geometry(item) in self.model.existing
        )
        if item is not None:
            hit = self.model.hits[self.model.visible[index.row()]]
            self.name.setText(item.name)
            self.meta.setText(
                f"0x{item.offset:X}–0x{item.end - 1:X}  ·  {item.rows} × {item.cols}  ·  "
                f"{item.dtype} {item.endian}-endian"
                + (f"  ·  {item.unit}" if item.unit else "")
            )
            method = getattr(hit, "layout", "")
            self.reason.setText(" · ".join(s for s in (method, hit.reason) if s))
        self._buttons()

    def _check(self, yes):
        if yes:
            self.model.checked.update(
                geometry(self.model.hits[i].definition) for i in self.model.visible
            )
            self.model.checked.difference_update(self.model.existing)
        else:
            self.model.checked.clear()
        if self.model.rowCount():
            self.model.dataChanged.emit(
                self.model.index(0),
                self.model.index(self.model.rowCount() - 1),
                [Qt.ItemDataRole.CheckStateRole],
            )
        self._buttons()

    def _buttons(self, *_):
        n = len(self.model.checked)
        item = self.current_definition()
        eligible = item is not None and geometry(item) not in self.model.existing
        self.add.setEnabled(bool(n) or eligible)
        self.add.setText(f"Add {n} maps" if n > 1 else "Add map")
        self.clear.setEnabled(bool(n))
        self.selection_count.setText(f"{n} selected" if n else "")
        self.check_shown.setEnabled(self._checkable_shown)
