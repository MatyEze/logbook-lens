import pytest


@pytest.fixture(scope="session")
def qapp():
    """One QApplication for every test that needs Qt widgets or pixmaps."""
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])
