import pytest

import app.main as main
from app.library import Library


@pytest.fixture(autouse=True)
def isolated_library(tmp_path, monkeypatch):
    """Every test gets an empty on-disk library, so tests never touch backend/data."""
    lib = Library(tmp_path / "data")
    monkeypatch.setattr(main, "LIBRARY", lib)
    return lib
