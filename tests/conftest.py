import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))


@pytest.fixture(autouse=True)
def egen_databas(tmp_path, monkeypatch):
    monkeypatch.setenv("FORMEDLA_DB", str(tmp_path / "test.db"))


@pytest.fixture
def demo():
    from formedla import demo as d, tjanst as t
    d.ladda()
    return t.logga_in(d.ADMIN, d.LOSEN), t.logga_in(d.FORMEDLARE, d.LOSEN)
