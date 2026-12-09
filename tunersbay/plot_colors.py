"""Colors for binary data and calibration plots on a light drawing surface."""

from PySide6.QtGui import QColor

BG = QColor("#ffffff")
INK = QColor("#202428")
MUTED = QColor("#454e58")
GRID = QColor("#d3d9df")
TRACE = QColor("#175d9b")
ORIGINAL = QColor("#95551c")
EDITED = QColor("#a33c13")
MAP = QColor("#096954")
SELECTION = QColor("#005a9e")
SELECTION_FILL = QColor(0, 100, 177, 32)
ROW_GUIDE = QColor(138, 91, 24, 170)
SURFACE_EDGE = QColor(38, 73, 104, 139)
AREA = QColor("#82a8ca")
OUTSIDE_AREA = QColor("#e0e4e8")
MAP_MARKERS = (MAP, QColor("#5e4d95"), QColor("#8a591e"), QColor("#355f88"))


def surface_color(height):
    """Map normalized physical height to the same blue scale at every plot size."""
    return QColor.fromHslF(0.567, 0.60, 0.83 - 0.46 * height)
