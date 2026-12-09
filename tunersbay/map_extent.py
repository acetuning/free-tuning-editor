"""Extend a map's definition into neighbouring bytes of the same image."""

from dataclasses import replace

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QSpinBox,
    QVBoxLayout,
)

from .maps import CODECS, display_value


def axis_width(axis):
    return CODECS[axis.dtype, axis.endian].size


def axis_span(axis, count):
    width = axis_width(axis)
    return (count - 1) * (axis.stride or width) + width


def adjacent_axes(definition):
    """Return axes directly preceding the table, closest first."""
    spans = []
    for key, axis, count in (
        ("x", definition.x, definition.cols),
        ("y", definition.y, definition.rows),
    ):
        if axis.offset is not None:
            spans.append((axis.offset, axis.offset + axis_span(axis, count), key))
    cursor = definition.offset
    result = []
    for start, end, key in sorted(spans, reverse=True):
        if end == cursor:
            result.append(key)
            cursor = start
    return tuple(result)


def extend_definition(
    definition,
    image_size,
    *,
    top=0,
    bottom=0,
    left=0,
    right=0,
    offset=None,
    recalculate_axes=False,
    x_values=None,
    y_values=None,
    x_offset=None,
    y_offset=None,
):
    """Reinterpret the existing bytes without changing the binary or inserting cells."""
    edges = (top, bottom, left, right)
    if any(type(n) is not int or n < 0 for n in edges) or not any(edges):
        raise ValueError(
            "Add at least one row or column; edge counts must be non-negative."
        )
    rows = top + definition.rows + bottom
    cols = left + definition.cols + right
    updated = replace(definition, rows=rows, cols=cols)
    major, minor = (left, top) if updated.column_major else (top, left)
    start = definition.offset - major * updated.stride - minor * updated.width
    updated = replace(updated, offset=start if offset is None else offset)
    axes = {}
    counts = {"x": cols, "y": rows}
    for key, axis, before, values, address in (
        ("x", definition.x, left, x_values, x_offset),
        ("y", definition.y, top, y_values, y_offset),
    ):
        if axis.offset is not None:
            step = axis.stride or axis_width(axis)
            axes[key] = replace(
                axis, offset=axis.offset - before * step if address is None else address
            )
        elif axis.values:
            labels = axis.values if values is None else tuple(values)
            if len(labels) != counts[key]:
                raise ValueError(
                    f"Enter {counts[key]} fixed {key.upper()} breakpoints, including the original labels."
                )
            if tuple(labels[before : before + len(axis.values)]) != axis.values:
                raise ValueError(
                    f"Keep the original {key.upper()} breakpoints in their original order."
                )
            axes[key] = replace(axis, values=labels)
        else:
            axes[key] = axis
    if recalculate_axes:
        order = adjacent_axes(definition)
        if not order:
            raise ValueError(
                "The original map has no immediately preceding axis block."
            )
        cursor = updated.offset
        for key in order:
            cursor -= axis_span(axes[key], counts[key])
            axes[key] = replace(axes[key], offset=cursor)
    updated = replace(updated, **axes)
    updated.validate(image_size)
    return updated


class ExtentDialog(QDialog):
    def __init__(self, parent, definition, image):
        super().__init__(parent)
        self.setWindowTitle("Extend map edges")
        self.setMinimumWidth(555)
        self.original = definition
        self.image = image
        self.definition = None
        layout = QVBoxLayout(self)
        layout.addWidget(
            QLabel(
                f"{definition.name}   ·   {definition.rows} rows × {definition.cols} columns"
            )
        )
        form = QFormLayout()
        layout.addLayout(form)
        self.edges = {}
        for label, keys in (
            ("Add rows", ("top", "bottom")),
            ("Add columns", ("left", "right")),
        ):
            line = QHBoxLayout()
            for key in keys:
                box = QSpinBox()
                box.setRange(0, min(len(image), 2**31 - 1))
                line.addWidget(QLabel(key.capitalize()))
                line.addWidget(box)
                self.edges[key] = box
                box.valueChanged.connect(self.update_preview)
            form.addRow(label, line)
        self.start = QLineEdit()
        self.start.setPlaceholderText("Automatic from the selected edges")
        self.start.textChanged.connect(self.update_preview)
        form.addRow("First data byte (file offset)", self.start)
        self.axis_fields = {}
        for key, axis in (("x", definition.x), ("y", definition.y)):
            if axis.offset is None and not axis.values:
                continue
            field = QLineEdit()
            if axis.values:
                field.setMaxLength(2**31 - 1)
                field.setText(", ".join(str(v) for v in axis.values))
                form.addRow(f"{key.upper()} fixed breakpoints", field)
            else:
                field.setPlaceholderText("Automatic")
                form.addRow(f"{key.upper()} first byte (file offset)", field)
            field.textChanged.connect(self.update_preview)
            self.axis_fields[key] = field
        self.adjacent = adjacent_axes(definition)
        self.recalc = QCheckBox("Recalculate immediately preceding axis addresses")
        self.recalc.setEnabled(bool(self.adjacent))
        self.recalc.toggled.connect(self.update_preview)
        layout.addWidget(self.recalc)
        self.preview = QLabel()
        self.preview.setWordWrap(True)
        layout.addWidget(self.preview)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.update_preview()

    @staticmethod
    def _address(text):
        text = text.strip()
        return int(text, 16 if text.lower().startswith("0x") else 10) if text else None

    def update_preview(self, *_):
        d = self.original
        try:
            kwargs = {key: box.value() for key, box in self.edges.items()}
            for key, field in self.axis_fields.items():
                axis = getattr(d, key)
                automatic = self.recalc.isChecked() and key in self.adjacent
                field.setEnabled(not automatic)
                if axis.values:
                    kwargs[key + "_values"] = [
                        float(v) for v in field.text().replace(",", " ").split()
                    ]
                elif not automatic:
                    kwargs[key + "_offset"] = self._address(field.text())
            new = extend_definition(
                d,
                len(self.image),
                **kwargs,
                offset=self._address(self.start.text()),
                recalculate_axes=self.recalc.isChecked(),
            )
            info = [
                f"{d.rows} × {d.cols} → {new.rows} × {new.cols}",
                f"Data bytes  0x{d.offset:X}–0x{d.end - 1:X} → 0x{new.offset:X}–0x{new.end - 1:X}",
                f"{'Column' if d.column_major else 'Row'} stride  {d.stride} → {new.stride} bytes",
            ]
            for key, count in (("x", new.cols), ("y", new.rows)):
                source, axis = getattr(d, key), getattr(new, key)
                if axis.offset is not None:
                    info.append(
                        f"{key.upper()} axis  0x{source.offset:X} → 0x{axis.offset:X}"
                    )
                    if (
                        axis.offset < new.end
                        and axis.offset + axis_span(axis, count) > new.offset
                    ):
                        info.append(
                            f"{key.upper()} axis intersects the table address span."
                        )
                if axis.offset is not None or axis.values:
                    first = display_value(axis.value(self.image, 0))
                    last = display_value(axis.value(self.image, count - 1))
                    info.append(
                        f"{key.upper()} first and last breakpoints  {first}  /  {last} {axis.unit}"
                    )
            info.append(
                f"First and last cells  {display_value(new.value(self.image, 0, 0))}  /  "
                f"{display_value(new.value(self.image, new.rows - 1, new.cols - 1))} {new.unit}"
            )
            if d.stride != new.stride:
                info.append(
                    "The new stride changes where successive rows or columns are read."
                )
            self.preview.setText("\n".join(info))
            self.definition = new
        except (ValueError, OverflowError) as error:
            self.definition = None
            self.preview.setText(str(error))
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            self.definition is not None
        )
