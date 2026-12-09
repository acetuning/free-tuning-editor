import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QIcon, QPalette
from PySide6.QtWidgets import QApplication, QStyleFactory

from . import __version__
from .workbench import Workbench


def configure(app):
    app.setApplicationName("Tuner'sBay")
    app.setApplicationVersion(__version__)
    app.setOrganizationName("Tuner'sBay")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    if sys.platform == "win32" and "windowsvista" in QStyleFactory.keys():
        app.setStyle("windowsvista")
    else:
        app.setStyle("Fusion")
    palette = app.style().standardPalette()
    colors = {
        "Window": "#f0f0f0",
        "WindowText": "#202020",
        "Base": "#ffffff",
        "AlternateBase": "#f7f7f7",
        "ToolTipBase": "#ffffe1",
        "ToolTipText": "#202020",
        "Text": "#202020",
        "Button": "#f0f0f0",
        "ButtonText": "#202020",
        "BrightText": "#ffffff",
        "Link": "#005a9e",
        "Highlight": "#0078d7",
        "HighlightedText": "#ffffff",
        "PlaceholderText": "#626262",
        "Mid": "#a0a0a0",
        "Dark": "#696969",
        "Light": "#ffffff",
    }
    for role, value in colors.items():
        palette.setColor(getattr(QPalette.ColorRole, role), QColor(value))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6d6d6d"))
    app.setPalette(palette)
    app.setStyleSheet("""
        QToolBar#projectBar { padding: 2px 6px; spacing: 4px; }
        QLabel#heading { font-size: 17px; font-weight: 600; }
        QLabel#paneTitle { font-size: 14px; font-weight: 600; }
        QLabel#muted, QLabel#fileLabel { color: #515151; }
        QListView#library::item { padding: 6px 6px; }
        QTableView { gridline-color: #d7d7d7; }
    """)
    app.setWindowIcon(QIcon(str(Path(__file__).with_name("assets") / "icon.png")))


class FileOpenEvents(QObject):
    """Receive Finder's document-open events in an already running application."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.FileOpen and event.file():
            self.window.open_path(event.file())
            return True
        return super().eventFilter(watched, event)


def main():
    app = QApplication(sys.argv)
    configure(app)
    window = Workbench()
    app.aboutToQuit.connect(window.finish_jobs)
    file_events = FileOpenEvents(window)
    app.installEventFilter(file_events)
    screen = app.primaryScreen()
    if screen:
        space = screen.availableGeometry()
        window.resize(min(1680, space.width() - 24), min(1050, space.height() - 40))
    if len(sys.argv) > 1 and not sys.argv[1].startswith("-"):
        window.open_path(sys.argv[1])
    window.showMaximized()
    return app.exec()
