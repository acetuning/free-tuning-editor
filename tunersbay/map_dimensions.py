"""Resize a map at its current file offset and preview the resulting definition."""

from dataclasses import replace

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractSpinBox, QHBoxLayout, QLabel, QSpinBox, QToolButton, QVBoxLayout, QWidget,
)

from .maps import MapDef


def resize_definition(initial: MapDef, image_size: int, *, cols: int, rows: int) -> MapDef:
    """Keep the original table/axis addresses and any explicit storage strides."""
    axes = {}
    for key, axis, count in (("x", initial.x, cols), ("y", initial.y, rows)):
        if type(count) is not int or count < 1:
            raise ValueError("Rows and columns must be positive integers.")
        if axis.values:
            if count > len(axis.values):
                raise ValueError(
                    f"{key.upper()} has {len(axis.values)} fixed breakpoints. "
                    "Add the missing breakpoints in Map properties to extend this axis."
                )
            axes[key] = replace(axis, values=axis.values[:count])
    updated = replace(initial, cols=cols, rows=rows, **axes)
    updated.validate(image_size)
    return updated


class MapDimensions(QWidget):
    definitionChanged = Signal(object)
    validityChanged = Signal(bool)

    def __init__(self, initial: MapDef, image, parent=None):
        super().__init__(parent)
        self._size = len(image)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.cols, self.rows = QSpinBox(), QSpinBox()
        for box, label, shrink, grow in (
            (self.cols, "X · Columns", Qt.ArrowType.LeftArrow, Qt.ArrowType.RightArrow),
            (self.rows, "Y · Rows", Qt.ArrowType.DownArrow, Qt.ArrowType.UpArrow),
        ):
            caption = QLabel(label)
            caption.setBuddy(box)
            controls.addWidget(caption)
            box.setAccessibleName(label)
            box.setRange(1, 2**31 - 1)
            box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.NoButtons)
            box.setAlignment(Qt.AlignmentFlag.AlignCenter)
            for step, arrow in ((-1, shrink), (1, grow)):
                button = QToolButton()
                button.setArrowType(arrow)
                action = "Decrease" if step < 0 else "Increase"
                hint = f"{action} {'columns' if box is self.cols else 'rows'}"
                button.setAccessibleName(hint)
                button.setToolTip(hint)
                button.setMinimumSize(32, 30)
                button.setAutoRepeat(True)
                button.clicked.connect(lambda checked=False, spin=box, n=step: spin.stepBy(n))
                controls.addWidget(button)
                if step == -1:
                    controls.addWidget(box)
            controls.addSpacing(6)
            box.valueChanged.connect(self._update_definition)
        controls.addStretch()
        self._message = QLabel()
        self._message.setWordWrap(True)
        layout.addWidget(self._message)
        self.set_initial(initial)

    def set_initial(self, initial: MapDef):
        """Replace the source and restore its dimensions without emitting an edit."""
        initial.validate(self._size)
        self._initial = self.definition = initial
        self.valid = True
        self.error = ""
        self._message.clear()
        self._message.hide()
        with QSignalBlocker(self.cols), QSignalBlocker(self.rows):
            self.cols.setValue(initial.cols)
            self.rows.setValue(initial.rows)

    def nudge(self, dx: int, dy: int):
        """Adjust both counts as one preview change, clamping each to at least one."""
        with QSignalBlocker(self.cols), QSignalBlocker(self.rows):
            self.cols.stepBy(dx)
            self.rows.stepBy(dy)
        self._update_definition()

    def _update_definition(self):
        was_valid = self.valid
        try:
            definition = resize_definition(
                self._initial, self._size, cols=self.cols.value(), rows=self.rows.value(),
            )
        except ValueError as exc:
            self.valid, self.error = False, str(exc)
            self._message.setText(self.error)
            self._message.show()
            if was_valid:
                self.validityChanged.emit(False)
            return
        previous = self.definition
        self.valid, self.error, self.definition = True, "", definition
        self._message.hide()
        if not was_valid:
            self.validityChanged.emit(True)
        if previous != definition or not was_valid:
            self.definitionChanged.emit(definition)
