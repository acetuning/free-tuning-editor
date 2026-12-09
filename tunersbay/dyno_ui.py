"""Native Qt plots for logged airflow estimates and illustrated catalog peaks."""

import math
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from . import dyno
from .plot_colors import BG, GRID, INK, ORIGINAL, TRACE


class DynoPlot(QWidget):
    def __init__(self, names):
        super().__init__()
        self.names = names
        self.colors = (
            [ORIGINAL, TRACE]
            if len(names) == 2
            else [ORIGINAL, QColor("#a33c13"), TRACE, QColor("#39479b")]
        )
        self.points = []
        self.setMinimumSize(410, 235)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), BG)
        inset = QRectF(49, 18, self.width() - 69, self.height() - 79)
        if not self.points:
            p.setPen(INK)
            p.drawText(
                self.rect(),
                Qt.AlignmentFlag.AlignCenter,
                "Open a log to plot RPM and airflow.",
            )
            return
        low_x, high_x = self.points[0][0], self.points[-1][0]
        high_x = max(high_x, low_x + 1)
        low_y = min(0, min(min(row[1:]) for row in self.points))
        high_y = max(
            10, math.ceil(max(max(row[1:]) for row in self.points) * 1.1 / 10) * 10
        )

        def at(x, y):
            return QPointF(
                inset.left() + (x - low_x) * inset.width() / (high_x - low_x),
                inset.bottom() - (y - low_y) * inset.height() / (high_y - low_y),
            )

        for i in range(5):
            fraction = i / 4
            x, y = (
                low_x + (high_x - low_x) * fraction,
                low_y + (high_y - low_y) * fraction,
            )
            a, b = at(low_x, y), at(high_x, y)
            p.setPen(QPen(GRID))
            p.drawLine(a, b)
            p.setPen(INK)
            p.drawText(
                QRectF(1, a.y() - 9, 43, 18), Qt.AlignmentFlag.AlignRight, f"{y:.0f}"
            )
            p.drawText(
                QRectF(at(x, low_y).x() - 27, inset.bottom() + 4, 54, 18),
                Qt.AlignmentFlag.AlignCenter,
                f"{x:.0f}",
            )
        p.drawText(
            QRectF(inset.left(), inset.bottom() + 20, inset.width(), 18),
            Qt.AlignmentFlag.AlignCenter,
            "Engine speed (rpm)",
        )
        for col, (name, color) in enumerate(zip(self.names, self.colors), 1):
            path = QPainterPath()
            path.moveTo(at(self.points[0][0], self.points[0][col]))
            for row in self.points[1:]:
                path.lineTo(at(row[0], row[col]))
            pen = QPen(color, 2)
            if len(self.names) == 4 and col in (1, 3):
                pen.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pen)
            if len(self.points) == 1:
                p.drawEllipse(at(self.points[0][0], self.points[0][col]), 3, 3)
            else:
                p.drawPath(path)
            width = self.width() / len(self.names)
            p.drawText(
                QRectF((col - 1) * width, self.height() - 20, width, 18),
                Qt.AlignmentFlag.AlignCenter,
                name,
            )


class LogPanel(QWidget):
    def __init__(self):
        super().__init__()
        self.rows = []
        form = QVBoxLayout(self)
        top = QHBoxLayout()
        choose = QPushButton("Open CSV / TSV…")
        choose.clicked.connect(self.open)
        top.addWidget(choose)
        self.filename = QLabel()
        top.addWidget(self.filename)
        top.addStretch()
        form.addLayout(top)
        self.rpm, self.maf, self.unit = QComboBox(), QComboBox(), QComboBox()
        self.unit.addItems(["g/s", "kg/h"])
        channels = QHBoxLayout()
        for text, widget in (
            ("Engine speed", self.rpm),
            ("Air mass flow", self.maf),
            ("Unit", self.unit),
        ):
            channels.addWidget(QLabel(text))
            channels.addWidget(widget, 1)
            widget.currentIndexChanged.connect(self.refresh)
        form.addLayout(channels)
        self.first, self.last = QSpinBox(), QSpinBox()
        selection = QHBoxLayout()
        for text, widget in (
            ("First data row", self.first),
            ("Last data row", self.last),
        ):
            widget.setRange(1, 1)
            widget.valueChanged.connect(self.refresh)
            selection.addWidget(QLabel(text))
            selection.addWidget(widget)
        selection.addStretch()
        form.addLayout(selection)
        self.plot = DynoPlot(["Estimated power (hp)", "Estimated torque (Nm)"])
        form.addWidget(self.plot, 1)
        self.summary = QLabel(
            "Select the measured airflow channel and its unit. The estimate uses MAF / 0.8."
        )
        self.summary.setWordWrap(True)
        form.addWidget(self.summary)

    def open(self):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "Open engine log",
            "",
            "Data logs (*.csv *.tsv *.txt *.log);;All files (*)",
        )
        if not path:
            return
        try:
            headers, rows = dyno.read_log(path)
            if not rows:
                raise ValueError("The log contains a header but no data rows")
        except (OSError, ValueError) as error:
            QMessageBox.warning(self, "Engine log", str(error))
            return
        self.rows = []
        self.filename.setText(Path(path).name)
        for widget, pattern in ((self.rpm, dyno.RPM), (self.maf, dyno.MAF)):
            widget.clear()
            widget.addItems(
                [f"{i + 1}. {heading.strip()}" for i, heading in enumerate(headers)]
            )
            widget.setCurrentIndex(
                next((i for i, h in enumerate(headers) if pattern.search(h)), -1)
            )
        units_header = (
            headers[self.maf.currentIndex()].lower()
            if self.maf.currentIndex() >= 0
            else ""
        )
        self.unit.setCurrentIndex(1 if "kg/h" in units_header else 0)
        self.first.setRange(1, len(rows))
        self.first.setValue(1)
        self.last.setRange(1, len(rows))
        self.last.setValue(len(rows))
        self.rows = rows
        self.refresh()

    def refresh(self, *_):
        if not self.rows:
            return
        rpm, maf = self.rpm.currentIndex(), self.maf.currentIndex()
        data = self.rows[self.first.value() - 1 : self.last.value()]
        points = (
            dyno.log_points(data, rpm, maf, self.unit.currentText())
            if rpm >= 0 and maf >= 0 and rpm != maf
            else []
        )
        self.plot.points = points
        self.plot.update()
        if points:
            hp = max(points, key=lambda row: row[1])
            nm = max(points, key=lambda row: row[2])
            self.summary.setText(
                f"{len(points):,} samples  ·  Peak {hp[1]} hp at {hp[0]:g} rpm  ·  "
                f"Peak {nm[2]} Nm at {nm[0]:g} rpm  ·  MAF estimate"
            )
        else:
            self.summary.setText(
                "No valid samples. Select distinct RPM and airflow columns and check the row range."
            )


class PeaksPanel(QWidget):
    def __init__(self):
        super().__init__()
        form = QVBoxLayout(self)
        self.peaks = []
        controls = QHBoxLayout()
        for title, initial in (
            ("Stock hp", 120),
            ("Modified hp", 150),
            ("Stock Nm", 230),
            ("Modified Nm", 275),
        ):
            spin = QSpinBox()
            spin.setRange(0, 100000)
            spin.setValue(initial)
            spin.valueChanged.connect(self.refresh)
            controls.addWidget(QLabel(title))
            controls.addWidget(spin)
            self.peaks.append(spin)
        form.addLayout(controls)
        extent = QHBoxLayout()
        self.rpm = QComboBox()
        self.rpm.addItems(["5000", "5750", "6000", "6500"])
        self.rpm.setCurrentText("6000")
        self.rpm.currentIndexChanged.connect(self.refresh)
        extent.addWidget(QLabel("End of RPM axis"))
        extent.addWidget(self.rpm)
        extent.addStretch()
        form.addLayout(extent)
        self.plot = DynoPlot(
            ["Stock (hp)", "Modified (hp)", "Stock (Nm)", "Modified (Nm)"]
        )
        form.addWidget(self.plot, 1)
        form.addWidget(
            QLabel(
                "Illustrated curves from four supplied peaks. Starting values are an example."
            )
        )
        self.refresh()

    def refresh(self, *_):
        self.plot.points = dyno.peak_curves(
            *(spin.value() for spin in self.peaks), int(self.rpm.currentText())
        )
        self.plot.update()


def show_dyno(parent):
    dialog = QDialog(parent)
    dialog.setWindowTitle("Power and torque estimates")
    dialog.resize(850, 520)
    form = QVBoxLayout(dialog)
    tabs = QTabWidget()
    panels = [LogPanel(), PeaksPanel()]
    tabs.addTab(panels[0], "Airflow log")
    tabs.addTab(panels[1], "Peak illustration")
    form.addWidget(tabs)
    row = QHBoxLayout()
    export = QPushButton("Save plot as PNG…")

    def save():
        plot = panels[tabs.currentIndex()].plot
        if not plot.points:
            QMessageBox.information(
                dialog, "Export plot", "Open a log with valid samples first."
            )
            return
        name, _ = QFileDialog.getSaveFileName(
            dialog, "Save plot", "power-torque.png", "PNG image (*.png)"
        )
        if name and not plot.grab().save(name, "PNG"):
            QMessageBox.warning(dialog, "Export plot", "The image could not be saved.")

    export.clicked.connect(save)
    row.addWidget(export)
    row.addStretch()
    close = QPushButton("Close")
    close.clicked.connect(dialog.accept)
    row.addWidget(close)
    form.addLayout(row)
    dialog.exec()
