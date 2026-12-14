from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from colf.chat.__main__ import FALLBACK_SHARED_WITH, open_memory, shared_name


class Expenses:
    def __init__(self, reply=None, error=None):
        self.reply, self.error = reply, error

    def categories(self):
        if self.error:
            raise self.error
        return self.reply


def test_shared_name_comes_from_service():
    assert shared_name(Expenses({"shared_with": "Alex"})) == "Alex"


def test_bot_starts_with_fallback_name_when_service_is_down(caplog):
    assert shared_name(Expenses(error=OSError("connection refused"))) == FALLBACK_SHARED_WITH == "Condivisa"
    assert "servizio spese non raggiungibile" in caplog.text


NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)


def test_open_memory_survives_a_broken_file(tmp_path):
    path = tmp_path / "m.sqlite"
    path.write_bytes(b"non un database" * 100)
    assert open_memory(path, lambda: NOW, lambda: ZoneInfo("UTC")) is None
    assert open_memory(tmp_path / "new" / "m.sqlite", lambda: NOW, lambda: ZoneInfo("UTC")) is not None
