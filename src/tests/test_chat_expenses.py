from datetime import date

import pytest

from colf.chat.modules.expenses import expense_card
from colf.chat import expenses
from colf.chat.expenses import ExpensesClient

ITEM = {"date": "2026-03-05", "description": "pizza", "category": "Food label", "personal_eur": "5.00",
        "shared_eur": "5.00", "shared": True, "amount": "10", "currency": "EUR"}


class Recorder:
    """Richiesta finta: registra le chiamate e risponde con `reply` (o solleva `error`)."""

    def __init__(self, reply=None, error=None):
        self.calls, self.reply, self.error = [], reply, error

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if self.error:
            raise self.error
        return self.reply


def test_busy_becomes_timeout():
    def request(*a): raise RuntimeError("HTTP 423: http://x - busy")
    with pytest.raises(TimeoutError):
        ExpensesClient(request).commit([{}])


def test_service_down_raises():
    def request(*a): raise OSError("connection refused")
    with pytest.raises(OSError):
        ExpensesClient(request).commit([{}])


def test_card_uses_configured_name():
    item = {"description": "pizza", "amount": "10", "currency": "EUR", "personal_eur": "5.00",
            "shared_eur": "5.00", "shared": True, "category": "Food label", "date": "2026-03-05"}
    assert "Alex sì" in expense_card([item], [], "Alex")


def test_remove_busy_becomes_timeout():
    with pytest.raises(TimeoutError):
        ExpensesClient(Recorder(error=RuntimeError("HTTP 423: http://x - busy"))).remove([ITEM])


def test_commit_and_remove_send_items_under_expenses_key():
    rec = Recorder(reply={"saved": []})
    client = ExpensesClient(rec)
    client.commit([ITEM])
    client.remove([ITEM])
    assert rec.calls == [("POST", "/api/expenses", {"expenses": [ITEM]}),
                         ("POST", "/api/expenses/remove", {"expenses": [ITEM]})]


def test_prepare_sends_today_and_returns_prepared_and_errors():
    proposal = {"date": "2026-03-05", "description": "pizza", "amount": "10", "currency": "EUR",
                "shared": True, "category": "Food"}
    rec = Recorder(reply={"prepared": [ITEM], "errors": ["x: data nel futuro"]})
    items, errors = ExpensesClient(rec).prepare([proposal], date(2026, 3, 5))
    assert rec.calls == [("POST", "/api/expenses/prepare",
                          {"today": "2026-03-05", "expenses": [proposal]})]
    assert items == [ITEM] and errors == ["x: data nel futuro"]


def test_categories_and_month_paths():
    rec = Recorder(reply={"categories": {}, "shared_with": "Alex", "hints": ""})
    client = ExpensesClient(rec)
    assert client.categories()["shared_with"] == "Alex"
    client.month(2026, 3)
    assert [c[:2] for c in rec.calls] == [("GET", "/api/categories"), ("GET", "/api/expenses?year=2026&month=3")]


def test_from_env_sends_bearer(monkeypatch):
    seen = {}

    def fake_client(base, headers, **kw):
        seen.update(base=base, headers=headers, **kw)
        return lambda *a: {}

    monkeypatch.setattr(expenses, "json_client", fake_client)
    ExpensesClient.from_env("http://127.0.0.1:8001/", "t")
    assert seen == {"base": "http://127.0.0.1:8001", "headers": {"Authorization": "Bearer t"}, "error_detail": True}


@pytest.mark.parametrize("method", ["commit", "remove"])
def test_read_timeout_on_write_is_not_busy(method):
    """Lettura scaduta: il servizio può aver scritto. Non deve sembrare "lock occupato" (riprovare = duplicati)."""
    client = ExpensesClient(Recorder(error=TimeoutError("timed out")))
    with pytest.raises(OSError, match="Nessuna risposta") as exc:
        getattr(client, method)([ITEM])
    assert not isinstance(exc.value, TimeoutError)


def test_only_http_423_is_timeout_error():
    for error in (RuntimeError("HTTP 422: http://x - detail"), RuntimeError("HTTP 502: http://x")):
        with pytest.raises(RuntimeError):
            ExpensesClient(Recorder(error=error)).commit([ITEM])
