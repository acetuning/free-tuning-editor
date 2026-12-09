import pytest
from PySide6.QtCore import QSettings

from tunersbay import map_database


@pytest.fixture(autouse=True)
def isolate_personal_map_database(tmp_path, monkeypatch):
    """Keep the editor tests independent of the user's current removable drive."""
    prefs = tmp_path / "test-settings.ini"
    monkeypatch.setattr(
        map_database,
        "QSettings",
        lambda: QSettings(str(prefs), QSettings.Format.IniFormat),
    )
    map_database.set_database_folder(tmp_path / "map-database")
