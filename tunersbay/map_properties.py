"""Map geometry, conversion and breakpoint editing on a local binary image."""

import math
from contextlib import ExitStack

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .calibration import Calibration
from .calibration_ui import CalibrationDialog
from .map_plot import MapPlot
from .maps import CODECS, FORMATS, Axis, MapDef, display_value, parse_decimal


def _combo(items, selected):
    widget = QComboBox()
    widget.addItems(items)
    widget.setCurrentText(selected)
    return widget


def _count(value):
    widget = QSpinBox()
    widget.setRange(1, 2_147_483_647)
    widget.setValue(value)
    return widget


def _number(text):
    return int(text, 16) if text.lower().startswith("0x") else int(text, 10)


def _line(value):
    return QLineEdit(str(value))


def _scale_controls(target, definition):
    target.reciprocal = QCheckBox("Reciprocal with raw offset")
    target.reciprocal.setChecked(definition.reciprocal)
    target.shift = _line(definition.reciprocal_shift)
    target.shift.setToolTip("Offset added to the raw value in the denominator")
    target.shift.setEnabled(definition.reciprocal)
    target.reciprocal.toggled.connect(target.shift.setEnabled)
    target.calculate_button = QPushButton("ƒ(x)  Calculate…")
    target.calculate_button.setAccessibleName("Calibration calculator")
    target.scale_row = QWidget()
    row = QHBoxLayout(target.scale_row)
    row.setContentsMargins(0, 0, 0, 0)
    for widget in (target.reciprocal, target.shift, target.calculate_button):
        row.addWidget(widget)


def _coefficients(target):
    return {
        "factor": float(parse_decimal(target.factor.text())),
        "bias": float(parse_decimal(target.bias.text())),
        "reciprocal": target.reciprocal.isChecked(),
        "reciprocal_shift": float(parse_decimal(target.shift.text()))
        if target.reciprocal.isChecked()
        else 0.0,
    }


class AxisForm(QWidget):
    def __init__(self, axis):
        super().__init__()
        self.form = QFormLayout(self)
        self.name = _line(axis.name)
        self.unit = _line(axis.unit)
        mode = (
            "Fixed values"
            if axis.values
            else "From file"
            if axis.offset is not None
            else "Cell index"
        )
        self.mode = _combo(["Cell index", "From file", "Fixed values"], mode)
        self.start = _line(hex(axis.offset or 0))
        self.dtype = _combo(list(FORMATS), axis.dtype)
        self.endian = _combo(["little", "big"], axis.endian)
        self.factor = _line(axis.factor)
        self.bias = _line(axis.bias)
        _scale_controls(self, axis)
        if mode == "Cell index" and not axis.scale_index:
            self.factor.setText("1")
            self.bias.setText("0")
            self.reciprocal.setChecked(False)
            self.shift.setText("0")
        self.stride = _line(axis.stride)
        self.fixed = QPlainTextEdit(", ".join(str(v) for v in axis.values))
        self.fixed.setMaximumHeight(80)
        for label, widget in (
            ("Name", self.name),
            ("Unit", self.unit),
            ("Breakpoints", self.mode),
            ("File offset (0x hex or decimal)", self.start),
            ("Data type", self.dtype),
            ("Byte order", self.endian),
            ("Factor", self.factor),
            ("Physical offset", self.bias),
            ("Calibration", self.scale_row),
            ("Distance between values (bytes, 0 = packed)", self.stride),
            ("Physical values, comma separated", self.fixed),
        ):
            self.form.addRow(label, widget)
        self.mode.currentTextChanged.connect(self._visibility)
        self._visibility(mode)

    def _visibility(self, mode):
        for widget in (
            self.start,
            self.dtype,
            self.endian,
            self.stride,
        ):
            self.form.setRowVisible(widget, mode == "From file")
        fixed = mode == "Fixed values"
        self.form.setRowVisible(self.fixed, fixed)
        for widget in (self.factor, self.bias):
            self.form.setRowVisible(widget, not fixed)
        self.reciprocal.setVisible(not fixed)
        self.shift.setVisible(not fixed)

    def read(self):
        mode = self.mode.currentText()
        name, unit = self.name.text().strip(), self.unit.text().strip()
        if mode == "Cell index":
            coefficients = _coefficients(self)
            scale = bool(
                coefficients["reciprocal"]
                or coefficients["factor"] != 1
                or coefficients["bias"] != 0
            )
            return Axis(name=name, unit=unit, scale_index=scale, **coefficients)
        if mode == "Fixed values":
            raw = self.fixed.toPlainText().strip()
            if not raw:
                raise ValueError("Enter the physical breakpoints")
            return Axis(
                name=name,
                unit=unit,
                values=tuple(
                    int(value) if value.strip().lstrip("+-").isdigit() else float(value)
                    for value in raw.replace("\n", ",").split(",")
                    if value.strip()
                ),
            )
        return Axis(
            name=name,
            unit=unit,
            offset=_number(self.start.text().strip()),
            dtype=self.dtype.currentText(),
            endian=self.endian.currentText(),
            **_coefficients(self),
            stride=_number(self.stride.text().strip()),
        )


class MapPropertiesDialog(QDialog):
    def __init__(self, definition, image, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Map properties")
        self.definition = definition
        self.image = image
        self.resize(910, 550)
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.plot = MapPlot(surface=True)
        self.plot.setMinimumWidth(210)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(self.tabs)
        splitter.addWidget(self.plot)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        splitter.setSizes([460, 420])
        layout.addWidget(splitter)
        page = QWidget()
        form = QFormLayout(page)
        self.tabs.addTab(page, "Map")
        self.name = _line(definition.name)
        self.start = _line(hex(definition.offset))
        self.rows, self.cols = _count(definition.rows), _count(definition.cols)
        self.dtype = _combo(list(FORMATS), definition.dtype)
        self.endian = _combo(["little", "big"], definition.endian)
        self.order = _combo(
            ["Row major", "Column major"],
            "Column major" if definition.column_major else "Row major",
        )
        self.stride = _line(definition.row_stride)
        self.unit = _line(definition.unit)
        self.factor, self.bias = _line(definition.factor), _line(definition.bias)
        _scale_controls(self, definition)
        self.description = QPlainTextEdit(definition.description)
        self.description.setMaximumHeight(65)
        for label, widget in (
            ("Name", self.name),
            ("File offset (0x hex or decimal)", self.start),
            ("Rows (Y)", self.rows),
            ("Columns (X)", self.cols),
            ("Data type", self.dtype),
            ("Byte order", self.endian),
            ("Storage order", self.order),
            ("Row/column stride (bytes, 0 = packed)", self.stride),
            ("Unit", self.unit),
            ("Factor", self.factor),
            ("Physical offset", self.bias),
            ("Calibration", self.scale_row),
            ("Description", self.description),
        ):
            form.addRow(label, widget)
        self.x, self.y = AxisForm(definition.x), AxisForm(definition.y)
        self.tabs.addTab(self.x, "X axis")
        self.tabs.addTab(self.y, "Y axis")
        self.preview = QLabel()
        self.preview.setTextFormat(Qt.TextFormat.PlainText)
        self.preview.setWordWrap(True)
        layout.addWidget(self.preview)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        for edit in self.findChildren(QLineEdit):
            edit.textChanged.connect(self._preview)
        for edit in self.findChildren(QPlainTextEdit):
            edit.textChanged.connect(self._preview)
        for combo in self.findChildren(QComboBox):
            combo.currentIndexChanged.connect(self._preview)
        for spin in self.findChildren(QSpinBox):
            spin.valueChanged.connect(self._preview)
        for target in (self, self.x, self.y):
            target.reciprocal.toggled.connect(self._preview)
            target.calculate_button.clicked.connect(
                lambda _checked=False, target=target: self.calculate(target)
            )
        self._preview()

    def _source_samples(self, target):
        definition = self._read()
        if target is self:
            r, c = definition.rows - 1, definition.cols - 1
            positions = dict.fromkeys(
                ((0, 0), (r, c), (0, c), (r, 0), (r // 2, c // 2))
            )
            return [
                (
                    f"Row {row + 1}, column {col + 1}",
                    definition.raw(self.image, row, col),
                )
                for row, col in positions
            ]
        axis, count = (
            (definition.x, definition.cols)
            if target is self.x
            else (definition.y, definition.rows)
        )
        positions = dict.fromkeys((0, count - 1, (count - 1) // 2))
        codec = CODECS[axis.dtype, axis.endian]

        def raw(index):
            if axis.values:
                return axis.values[index]
            if axis.offset is None:
                return index
            return codec.unpack_from(
                self.image, axis.offset + index * (axis.stride or codec.size)
            )[0]

        return [(f"Breakpoint {index + 1}", raw(index)) for index in positions]

    def calculate(self, target):
        fixed = target is not self and target.mode.currentText() == "Fixed values"
        controls = (target.factor, target.bias, target.reciprocal, target.shift)
        saved = (
            target.factor.text(),
            target.bias.text(),
            target.reciprocal.isChecked(),
            target.shift.text(),
        )
        saved_fixed = target.fixed.toPlainText() if fixed else ""
        try:
            current = (
                Calibration(
                    float(parse_decimal(saved[0])),
                    float(parse_decimal(saved[1])),
                    saved[2],
                    float(parse_decimal(saved[3])),
                )
                if not fixed
                else Calibration()
            )
        except (ValueError, ArithmeticError):
            current = Calibration()
        try:
            samples = self._source_samples(target)
            fixed_values = target.read().values if fixed else ()
        except (ValueError, ArithmeticError):
            samples, fixed_values = [], ()

        def apply_fields(values):
            with ExitStack() as stack:
                for control in controls:
                    stack.enter_context(QSignalBlocker(control))
                target.factor.setText(values[0])
                target.bias.setText(values[1])
                target.reciprocal.setChecked(values[2])
                target.shift.setEnabled(values[2])
                target.shift.setText(values[3])
            self._preview()

        def preview(cal):
            if fixed:
                if not fixed_values:
                    raise ValueError("Enter numeric fixed breakpoints first")
                result = [cal.forward(v) for v in fixed_values]
                if not all(math.isfinite(v) for v in result):
                    raise ValueError("The fixed breakpoints must stay finite")
                target.fixed.setPlainText(", ".join(str(v) for v in result))
            else:
                apply_fields(
                    (str(cal.factor), str(cal.bias), cal.reciprocal, str(cal.shift))
                )

        title = (
            "Map values"
            if target is self
            else "X axis"
            if target is self.x
            else "Y axis"
        )
        dialog = CalibrationDialog(title, current, samples, preview, self)
        if not dialog.exec():
            if fixed:
                target.fixed.setPlainText(saved_fixed)
            else:
                apply_fields(saved)

    def _read(self):
        definition = MapDef(
            self.name.text().strip(),
            _number(self.start.text().strip()),
            self.rows.value(),
            self.cols.value(),
            self.dtype.currentText(),
            self.endian.currentText(),
            float(parse_decimal(self.factor.text())),
            float(parse_decimal(self.bias.text())),
            self.unit.text().strip(),
            self.x.read(),
            self.y.read(),
            _number(self.stride.text().strip()),
            self.order.currentIndex() == 1,
            self.description.toPlainText().strip(),
            reciprocal=self.reciprocal.isChecked(),
            reciprocal_shift=float(parse_decimal(self.shift.text()))
            if self.reciprocal.isChecked()
            else 0.0,
        )
        definition.validate(len(self.image))
        return definition

    def _preview(self, *_):
        try:
            definition = self._read()
            sample = [
                display_value(definition.value(self.image, 0, col))
                for col in range(min(5, definition.cols))
            ]
            self.preview.setText(
                f"0x{definition.offset:X}–0x{definition.end - 1:X}  ·  First row: "
                + "   ".join(sample)
            )
            self.plot.set_map(definition, self.image, None)
            valid = True
        except (ValueError, OverflowError) as error:
            self.preview.setText(str(error))
            self.plot.set_map(None, None, None)
            valid = False
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(valid)

    def accept(self):
        try:
            self.definition = self._read()
        except (ValueError, OverflowError):
            self._preview()
            return
        super().accept()
