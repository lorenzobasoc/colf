from colf.chat.__main__ import FALLBACK_SHARED_WITH, shared_name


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
