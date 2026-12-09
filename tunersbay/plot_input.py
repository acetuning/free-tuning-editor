"""Input shared by the address waveform and native map surfaces."""

import sys

from PySide6.QtCore import QEvent, QKeyCombination, QPointF, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QApplication


def install_zoom_shortcuts(parent, callback):
    """Give child controls the same shortcuts as the plot under Qt's shortcut map."""
    mod = Qt.KeyboardModifier
    modifiers = (
        (mod.ControlModifier, mod.MetaModifier)
        if sys.platform == "darwin"
        else (mod.ControlModifier,)
    )
    for step, keys in (
        (1, (Qt.Key.Key_Plus, Qt.Key.Key_Equal)),
        (-1, (Qt.Key.Key_Minus,)),
    ):
        shortcut = QShortcut(parent)
        shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        shortcut.setKeys(
            [
                QKeySequence(QKeyCombination(base | shift | pad, key))
                for base in modifiers
                for shift in (mod.NoModifier, mod.ShiftModifier)
                for pad in (mod.NoModifier, mod.KeypadModifier)
                for key in keys
            ]
        )
        shortcut.activated.connect(lambda direction=step: callback(direction))


def zoom_step(event):
    key = event.key()
    if key not in (Qt.Key.Key_Plus, Qt.Key.Key_Equal, Qt.Key.Key_Minus):
        return 0
    mods = event.modifiers() & ~(
        Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.KeypadModifier
    )
    # By default Cocoa maps Command to Qt.ControlModifier and physical Control to Meta.
    if mods != Qt.KeyboardModifier.ControlModifier and not (
        sys.platform == "darwin" and mods == Qt.KeyboardModifier.MetaModifier
    ):
        return 0
    return -1 if key == Qt.Key.Key_Minus else 1


def wheel_pixels(widget, event):
    """Qt delivers deltas in scrolling direction, including natural scrolling."""
    pixels = event.pixelDelta()
    if not pixels.isNull():
        return QPointF(pixels)
    per_notch = QApplication.wheelScrollLines() * widget.fontMetrics().lineSpacing()
    return QPointF(event.angleDelta()) * (per_notch / 120.0)


def native_scroll(event, pan):
    if event.type() != QEvent.Type.NativeGesture:
        return False
    gesture = event.gestureType()
    if gesture == Qt.NativeGestureType.PanNativeGesture:
        pan(event.delta())
    elif gesture not in (
        Qt.NativeGestureType.ZoomNativeGesture,
        Qt.NativeGestureType.SmartZoomNativeGesture,
    ):
        return False
    event.accept()
    return True
