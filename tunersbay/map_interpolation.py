"""Interpolation of a rectangular selection using edges, corners or a centre."""

from decimal import Decimal
from math import hypot

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)


MODES = {
    "Left to right": ("Left", "Right"),
    "Top to bottom": ("Top", "Bottom"),
    "Four corners": ("Top left", "Top right", "Bottom left", "Bottom right"),
    "Five points": ("Top left", "Top right", "Bottom left", "Bottom right", "Centre"),
}


def interpolation_value(mode, values, x, y):
    def lerp(a, b, fraction):
        return a + (b - a) * fraction

    if mode == "Left to right":
        return lerp(*values, x)
    if mode == "Top to bottom":
        return lerp(*values, y)
    top = lerp(values[0], values[1], x)
    bottom = lerp(values[2], values[3], x)
    value = lerp(top, bottom, y)
    if mode == "Five points":
        weight = Decimal(
            str(max(0, 1 - hypot(float(x) - 0.5, float(y) - 0.5) / hypot(0.5, 0.5)))
        )
        value = lerp(value, values[4], weight)
    return value


def interpolate_selection(parent, definition, image, rect):
    top, bottom, left, right = rect.top(), rect.bottom(), rect.left(), rect.right()
    if top == bottom and left == right:
        raise ValueError("Select at least two cells to interpolate")
    dialog = QDialog(parent)
    dialog.setWindowTitle("Interpolate selection")
    layout = QVBoxLayout(dialog)
    form = QFormLayout()
    layout.addLayout(form)
    mode = QComboBox()
    if left < right:
        mode.addItem("Left to right")
    if top < bottom:
        mode.addItem("Top to bottom")
    if left < right and top < bottom:
        mode.addItems(["Four corners", "Five points"])
        mode.setCurrentText("Four corners")
    form.addRow("Method", mode)
    points = {
        "Left": (top, left),
        "Right": (top, right),
        "Top": (top, left),
        "Bottom": (bottom, left),
        "Top left": (top, left),
        "Top right": (top, right),
        "Bottom left": (bottom, left),
        "Bottom right": (bottom, right),
        "Centre": ((top + bottom) // 2, (left + right) // 2),
    }
    fields = {}
    for name, (r, c) in points.items():
        fields[name] = QLineEdit(str(definition.value(image, r, c)))
        form.addRow(name, fields[name])
    strength = QSpinBox()
    strength.setRange(0, 200)
    strength.setValue(100)
    strength.setSuffix(" %")
    form.addRow("Strength", strength)
    status = QLabel()
    status.setWordWrap(True)
    layout.addWidget(status)
    buttons = QDialogButtonBox(
        QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
    )
    layout.addWidget(buttons)
    writes = []

    def show_fields(method):
        for name, field in fields.items():
            form.setRowVisible(field, name in MODES[method])

    def accept():
        writes.clear()
        try:
            values = [
                Decimal(fields[name].text().strip())
                for name in MODES[mode.currentText()]
            ]
            amount = Decimal(strength.value()) / 100
            for r in range(top, bottom + 1):
                y = Decimal(r - top) / max(1, bottom - top)
                for c in range(left, right + 1):
                    x = Decimal(c - left) / max(1, right - left)
                    old = Decimal(str(definition.value(image, r, c)))
                    target = interpolation_value(mode.currentText(), values, x, y)
                    new = definition.encode(old + (target - old) * amount)
                    writes.append((definition.cell_offset(r, c), new))
        except (ValueError, ArithmeticError) as error:
            status.setText(f"Cannot apply interpolation: {error}")
            return
        dialog.accept()

    show_fields(mode.currentText())
    mode.currentTextChanged.connect(show_fields)
    buttons.accepted.connect(accept)
    buttons.rejected.connect(dialog.reject)
    return writes if dialog.exec() == QDialog.DialogCode.Accepted else []
