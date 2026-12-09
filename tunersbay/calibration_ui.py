"""Native factor/offset calculator for a map or a breakpoint axis."""

import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .calibration import (
    expression_calibration,
    formula_calibration,
    from_points,
)
from .maps import parse_decimal


def _fields(values):
    return [QLineEdit(str(x)) for x in values]


def _formula_page(caption, names, current):
    page = QWidget()
    form = QFormLayout(page)
    form.addRow(QLabel(caption))
    fields = _fields(current)
    for name, field in zip(names, fields):
        form.addRow(name, field)
    return page, fields


class CalibrationDialog(QDialog):
    """The preview callback updates only the uncommitted map properties."""

    def __init__(self, title, current, samples, preview, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Calibration calculator · {title}")
        self.resize(540, 445)
        self.setSizeGripEnabled(True)
        self.calibration = None
        self.preview = preview
        self.test_direction = 0
        layout = QVBoxLayout(self)
        self.mode = QComboBox()
        self.mode.addItems(
            [
                "Linear formula",
                "Reciprocal formula",
                "Expression",
                "Reference pairs",
                "Points from image",
            ]
        )
        layout.addWidget(self.mode)
        self.pages = QStackedWidget()
        layout.addWidget(self.pages)
        page, self.linear = _formula_page(
            "output = ((input + A) × B + C) / D",
            ["A · Input offset", "B · Multiplier", "C · Additive term", "D · Divisor"],
            [
                0,
                current.factor if not current.reciprocal else 1,
                current.bias if not current.reciprocal else 0,
                1,
            ],
        )
        self.pages.addWidget(page)
        page, self.inverse = _formula_page(
            "output = A / (B × input + C) + D",
            [
                "A · Numerator",
                "B · Multiplier",
                "C · Denominator offset",
                "D · Output offset",
            ],
            [
                current.factor if current.reciprocal else 1,
                1,
                current.shift if current.reciprocal else 0,
                current.bias if current.reciprocal else 0,
            ],
        )
        self.pages.addWidget(page)

        page = QWidget()
        form = QFormLayout(page)
        self.expression = QComboBox()
        self.expression.setEditable(True)
        self.expression.addItems(
            [
                "x * P1 + P2",
                "P1 / (x + P2) + P3",
                "((x + P1) * P2 + P3) / P4",
                "P1 / (P2 * x + P3) + P4",
            ]
        )
        form.addRow("Expression", self.expression)
        self.params = _fields([1, 0, 0, 1])
        for i, field in enumerate(self.params, 1):
            form.addRow(f"P{i}", field)
        self.pages.addWidget(page)

        page = QWidget()
        grid = QGridLayout(page)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        grid.setHorizontalSpacing(14)
        grid.addWidget(QLabel("Raw value"), 0, 1)
        grid.addWidget(QLabel("Displayed value"), 0, 2)
        self.pairs = []
        for i in range(3):
            raw, shown = _fields(["", ""])
            grid.addWidget(QLabel(f"Point {i + 1}"), i + 1, 0)
            grid.addWidget(raw, i + 1, 1)
            grid.addWidget(shown, i + 1, 2)
            self.pairs.append((raw, shown))
        self.pages.addWidget(page)

        page = QWidget()
        grid = QGridLayout(page)
        grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        grid.setHorizontalSpacing(14)
        self.samples = samples
        self.corners = []
        grid.setColumnStretch(0, 2)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(2, 2)
        grid.addWidget(QLabel("Source position"), 0, 0)
        grid.addWidget(QLabel("Raw value"), 0, 1)
        grid.addWidget(QLabel("Displayed value"), 0, 2)
        for i in range(3):
            where = QComboBox()
            for index, (name, value) in enumerate(samples):
                where.addItem(name, index)
            where.setCurrentIndex(min(i, len(samples) - 1))
            raw = QLabel()
            shown = QLineEdit()
            grid.addWidget(where, i + 1, 0)
            grid.addWidget(raw, i + 1, 1)
            grid.addWidget(shown, i + 1, 2)
            self.corners.append((where, raw, shown))
        self.pages.addWidget(page)

        self.swap = QCheckBox(
            "The formula takes a displayed value and returns a raw value"
        )
        self.three = QCheckBox("Fit a reciprocal curve using three points")
        layout.addWidget(self.swap)
        layout.addWidget(self.three)

        self.result = QLabel()
        self.result.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        box = QGroupBox("Test conversion")
        row = QHBoxLayout(box)
        self.test_raw = QLineEdit()
        self.test_physical = QLineEdit()
        row.addWidget(QLabel("Raw"))
        row.addWidget(self.test_raw)
        row.addWidget(QLabel("↔   Displayed"))
        row.addWidget(self.test_physical)
        layout.addWidget(box)
        self.error = QLabel()
        self.error.setWordWrap(True)
        layout.addWidget(self.error)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        if samples:
            self.test_raw.setText(str(samples[0][1]))
            for pair, (_, raw) in zip(self.pairs, samples):
                pair[0].setText(str(raw))
        self.mode.setCurrentIndex(1 if current.reciprocal else 0)
        self.mode.currentIndexChanged.connect(self.recalculate)
        self.swap.toggled.connect(self.recalculate)
        self.three.toggled.connect(self.recalculate)
        for field in [
            *self.linear,
            *self.inverse,
            *self.params,
            *(f for pair in self.pairs for f in pair),
        ]:
            field.textChanged.connect(self.recalculate)
        self.expression.currentTextChanged.connect(self.recalculate)
        for where, _, shown in self.corners:
            where.currentIndexChanged.connect(self.recalculate)
            shown.textChanged.connect(self.recalculate)
        self.test_raw.textEdited.connect(lambda *_: self.try_value(0))
        self.test_physical.textEdited.connect(lambda *_: self.try_value(1))
        self.recalculate()

    def recalculate(self, *_):
        mode = self.mode.currentIndex()
        self.pages.setCurrentIndex(mode)
        self.swap.setVisible(mode < 3)
        self.three.setVisible(mode >= 3)
        three = self.three.isChecked()
        for field in (*self.pairs[2], *self.corners[2]):
            field.setEnabled(three)
        for where, raw, _shown in self.corners:
            idx = where.currentData()
            raw.setText(str(self.samples[idx][1]) if idx is not None else "—")
        try:
            if mode <= 1:
                fields = self.inverse if mode else self.linear
                result = formula_calibration(
                    [f.text() for f in fields], bool(mode), self.swap.isChecked()
                )
            elif mode == 2:
                result = expression_calibration(
                    self.expression.currentText(),
                    [f.text() for f in self.params],
                    self.swap.isChecked(),
                )
            else:
                if mode == 3:
                    pairs = [(x.text(), y.text()) for x, y in self.pairs]
                else:
                    if not self.samples:
                        raise ValueError("No reference points available")
                    pairs = [
                        (raw.text(), shown.text()) for _, raw, shown in self.corners
                    ]
                result = from_points(pairs[: 3 if three else 2], three)
            self.preview(result)
            self.calibration = result
            self.result.setText(
                f"Displayed = {result.formula()}\nFactor {result.factor:.12g}    Offset {result.bias:.12g}"
                + (
                    f"    Raw denominator offset {result.shift:.12g}"
                    if result.reciprocal
                    else ""
                )
            )
            self.try_value(self.test_direction)
        except (ValueError, ArithmeticError) as error:
            self.calibration = None
            (self.test_raw if self.test_direction else self.test_physical).clear()
            self.result.clear()
            self.error.setText(str(error))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            self.calibration is not None
        )

    def try_value(self, direction):
        self.test_direction = direction
        if self.calibration is None:
            return
        src, dest = (
            (self.test_physical, self.test_raw)
            if direction
            else (self.test_raw, self.test_physical)
        )
        try:
            if src.text().strip():
                value = float(parse_decimal(src.text()))
                number = (
                    self.calibration.backward(value)
                    if direction
                    else self.calibration.forward(value)
                )
                if not math.isfinite(number):
                    raise ValueError(
                        "Test result is outside the finite numerical range"
                    )
                dest.setText(f"{number:.14g}")
            else:
                dest.clear()
            self.error.clear()
        except (ValueError, ArithmeticError) as error:
            dest.clear()
            self.error.setText(str(error))
