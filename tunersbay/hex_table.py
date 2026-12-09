"""A Qt table with a small sliding row window and a full-file scrollbar."""

from PySide6.QtCore import QItemSelection, QItemSelectionModel, Qt, QTimer
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QAbstractItemView,
    QApplication,
    QLineEdit,
    QScrollBar,
    QTableView,
)


class HexTable(QTableView):
    def __init__(self, model):
        super().__init__()
        self._moving = False
        self._anchor = None
        self._cursor = None
        self._selection = None
        self._dragging = False
        self._column_anchor = None
        self.file_scroll = QScrollBar(Qt.Orientation.Vertical)
        self.file_scroll.setAccessibleName("File rows")
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerItem)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setModel(model)
        self.file_scroll.valueChanged.connect(self.scroll_file)
        self.verticalScrollBar().valueChanged.connect(self._local_scroll)
        self.selectionModel().selectionChanged.connect(self._read_selection)
        self.selectionModel().currentChanged.connect(self._read_current)
        self._defer_scroll = QTimer(self)
        self._defer_scroll.setSingleShot(True)
        self._defer_scroll.timeout.connect(self._recenter)

    def visible_rows(self):
        return max(
            1,
            self.viewport().height()
            // max(1, self.verticalHeader().defaultSectionSize()),
        )

    def configure_scroll(self):
        m = self.model()
        self._moving = True
        try:
            self._cursor = self._anchor = self._selection = None
            self.file_scroll.setRange(0, max(0, m.file_rows() - self.visible_rows()))
            self.file_scroll.setPageStep(self.visible_rows())
            self.file_scroll.setValue(0)
            self.file_scroll.setVisible(self.file_scroll.maximum() > 0)
        finally:
            self._moving = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "file_scroll") and self.model() is not None:
            rows = self.visible_rows()
            model = self.model()
            if rows + 8 > model.window_rows:
                self._moving = True
                try:
                    model.window_rows = 2 * rows + 8
                    model.shift_window(
                        min(
                            model.first_row,
                            max(0, model.file_rows() - model.window_rows),
                        )
                    )
                    self._restore_selection()
                finally:
                    self._moving = False
            self.file_scroll.setPageStep(rows)
            self.file_scroll.setRange(0, max(0, self.model().file_rows() - rows))
            self.file_scroll.setVisible(self.file_scroll.maximum() > 0)
            self.scroll_file(self.file_scroll.value())

    def _read_current(self, index, previous):
        if not self._moving and index.isValid():
            self._cursor = self.model().first_row + index.row(), index.column()

    def _read_selection(self, *_):
        if self._moving:
            return
        selected = self.selectionModel().selection()
        if selected:
            box = selected[0]
            first = self.model().first_row
            self._selection = (
                first + box.top(),
                box.left(),
                first + box.bottom(),
                box.right(),
            )
        else:
            self._selection = None

    def _local_scroll(self, row):
        if self._moving:
            return
        absolute = self.model().first_row + row
        was = self.file_scroll.blockSignals(True)
        self.file_scroll.setValue(absolute)
        self.file_scroll.blockSignals(was)
        # Native mouse-wheel/key scrolling may reach a buffer edge. Re-center
        # after Qt has finished processing this input and its selection changes.
        if self.model().file_rows() > self.model().rowCount():
            self._defer_scroll.start(0)

    def _recenter(self):
        self.scroll_file(self.file_scroll.value())

    def scroll_file(self, top):
        if self._moving:
            return
        m = self.model()
        top = max(0, min(top, self.file_scroll.maximum()))
        visible = self.visible_rows()
        capacity = m.window_rows
        maximum = max(0, m.file_rows() - capacity)
        current = m.first_row
        near_start = top - current < 4 and current > 0
        near_end = top + visible > current + capacity - 4 and current < maximum
        first = (
            max(0, min(maximum, top - max(4, (capacity - visible) // 2)))
            if (near_start or near_end)
            else current
        )
        self._moving = True
        try:
            if first != current:
                if self.state() == QAbstractItemView.State.EditingState:
                    field = self.indexWidget(self.currentIndex())
                    if isinstance(field, QLineEdit):
                        if not m.setData(
                            self.currentIndex(), field.text(), Qt.ItemDataRole.EditRole
                        ):
                            self.file_scroll.setValue(
                                current + self.verticalScrollBar().value()
                            )
                            field.setFocus()
                            return False
                        self.closeEditor(
                            field, QAbstractItemDelegate.EndEditHint.NoHint
                        )
                m.shift_window(first)
                self._restore_selection()
            self.verticalScrollBar().setValue(top - first)
            self.file_scroll.setValue(top)
        finally:
            self._moving = False
        return True

    def _restore_selection(self):
        m = self.model()
        sm = self.selectionModel()
        flags = QItemSelectionModel.SelectionFlag
        if self._cursor:
            r, c = self._cursor
            sm.setCurrentIndex(m.index(r - m.first_row, c), flags.NoUpdate)
        if self._selection:
            r, c, last, right = self._selection
            r = max(r, m.first_row) - m.first_row
            last = min(last, m.first_row + m.rowCount() - 1) - m.first_row
            if r <= last:
                sm.select(
                    QItemSelection(m.index(r, c), m.index(last, right)),
                    flags.ClearAndSelect,
                )
                return
        sm.clearSelection()

    def global_selection(self):
        return self._selection

    def set_file_selection(self, rect):
        """Store an absolute rectangle and expose only its intersection with Qt's row window."""
        self._selection = rect
        self._moving = True
        try:
            self._restore_selection()
        finally:
            self._moving = False

    def current_offset(self):
        if self._cursor is None:
            return 0
        row, col = self._cursor
        m = self.model()
        return max(0, m.first + (row * m.columns + col) * m.width)

    def choose(self, row, col, *, extend=False):
        top = self.file_scroll.value()
        visible = self.visible_rows()
        if (
            not top <= row < top + visible
            and self.scroll_file(row if row < top else row - visible + 1) is False
        ):
            return
        if not self._anchor or not extend:
            self._anchor = row, col
        a, b = self._anchor
        self._cursor = row, col
        self._selection = min(a, row), min(b, col), max(a, row), max(b, col)
        self._moving = True
        try:
            self._restore_selection()
        finally:
            self._moving = False

    def selectAll(self):
        m = self.model()
        if not m.file_rows():
            return
        self.set_file_selection((0, 0, m.file_rows() - 1, m.columns - 1))

    def select_file_column(self, column):
        m = self.model()
        if not m.file_rows():
            return
        if (
            self._column_anchor is None
            or not QApplication.keyboardModifiers() & Qt.KeyboardModifier.ShiftModifier
        ):
            self._column_anchor = column
        self.set_file_selection(
            (
                0,
                min(self._column_anchor, column),
                m.file_rows() - 1,
                max(self._column_anchor, column),
            )
        )

    def mousePressEvent(self, event):
        index = self.indexAt(event.position().toPoint())
        left = event.button() == Qt.MouseButton.LeftButton and index.isValid()
        extend = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        anchor = self._anchor
        super().mousePressEvent(event)
        if left:
            self._column_anchor = None
            row, col = self.model().first_row + index.row(), index.column()
            self._dragging = True
            if extend and anchor is not None:
                self._anchor = anchor
                self.choose(row, col, extend=True)
            else:
                self._anchor = row, col

    def mouseMoveEvent(self, event):
        super().mouseMoveEvent(event)
        if (
            self._dragging
            and self._anchor
            and event.buttons() & Qt.MouseButton.LeftButton
        ):
            index = self.indexAt(event.position().toPoint())
            if index.isValid():
                self.choose(
                    self.model().first_row + index.row(), index.column(), extend=True
                )

    def mouseReleaseEvent(self, event):
        selection = self._selection
        super().mouseReleaseEvent(event)
        if self._dragging and selection is not None:
            self._selection = selection
            self._moving = True
            try:
                self._restore_selection()
            finally:
                self._moving = False
        self._dragging = False

    def keyPressEvent(self, event):
        m = self.model()
        if (
            not self._cursor
            or not m.doc
            or not m.doc.data
            or self.state() == QAbstractItemView.State.EditingState
        ):
            return super().keyPressEvent(event)
        if event.matches(QKeySequence.StandardKey.SelectAll):
            self.selectAll()
            event.accept()
            return
        key = event.key()
        row, col = self._cursor
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        extend = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
        step = self.visible_rows()
        if key == Qt.Key.Key_Up:
            row -= 1
        elif key == Qt.Key.Key_Down:
            row += 1
        elif key == Qt.Key.Key_PageUp:
            row -= step
        elif key == Qt.Key.Key_PageDown:
            row += step
        elif key == Qt.Key.Key_Home:
            row, col = (0 if ctrl else row), 0
        elif key == Qt.Key.Key_End:
            row, col = (m.file_rows() - 1 if ctrl else row), m.columns - 1
        elif key in (Qt.Key.Key_Tab, Qt.Key.Key_Backtab):
            col += -1 if key == Qt.Key.Key_Backtab or extend else 1
            extend = False
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right):
            col = (
                max(0, col - 1)
                if key == Qt.Key.Key_Left
                else min(m.columns - 1, col + 1)
            )
        else:
            return super().keyPressEvent(event)
        row = min(max(0, row), m.file_rows() - 1)
        first_cell = max(0, (-m.first + m.width - 1) // m.width)
        last_cell = (len(m.doc.data) - 1 - m.first) // m.width
        row, col = divmod(
            max(first_cell, min(last_cell, row * m.columns + col)), m.columns
        )
        self.choose(row, col, extend=extend)
        event.accept()
