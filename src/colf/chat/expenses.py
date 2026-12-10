"""Client HTTP del servizio spese (money-ledger): nessuna logica di dominio, solo chiamate e traduzione degli errori."""
from datetime import date
from typing import Callable

from colf.http import json_client


class ExpensesClient:
    def __init__(self, request: Callable):
        self.request = request

    @classmethod
    def from_env(cls, url: str, token: str) -> "ExpensesClient":
        return cls(json_client(url.rstrip("/"), {"Authorization": f"Bearer {token}"}, error_detail=True))

    def categories(self) -> dict:
        return self.request("GET", "/api/categories")

    def month(self, year: int, month: int) -> dict:
        return self.request("GET", f"/api/expenses?year={year}&month={month}")

    def prepare(self, expenses: list[dict], today: date) -> tuple[list[dict], list[str]]:
        data = self.request("POST", "/api/expenses/prepare", {"today": today.isoformat(), "expenses": expenses})
        return data["prepared"], data["errors"]

    def commit(self, items: list[dict]) -> None:
        self._write("/api/expenses", items)

    def remove(self, items: list[dict]) -> None:
        self._write("/api/expenses/remove", items)

    def _write(self, path: str, items: list[dict]) -> None:
        try:
            self.request("POST", path, {"expenses": items})
        except RuntimeError as error:
            if str(error).startswith("HTTP 423"):  # lock occupato: nulla è cambiato
                raise TimeoutError("Foglio occupato, riprova tra poco") from error
            raise
        except TimeoutError as error:  # lettura scaduta: il servizio può aver scritto, quindi non è "occupato"
            raise OSError("Nessuna risposta dal servizio spese") from error
