"""Modulo spese: il servizio money-ledger, via HTTP."""
from datetime import date
from decimal import Decimal
from typing import Callable

from colf.chat import cards
from colf.chat.expenses import ExpensesClient
from colf.chat.modules.base import DATE, Result, Tool, obj

PROMPT = """
Spese:
- Ogni spesa: descrizione, importo nella valuta in cui è stata pagata, codice valuta ISO (es. EUR, USD), data, categoria, `quota_condivisa` vero se divisa a metà. Il codice converte in EUR.
- Una spesa già registrata non puoi modificarla né cancellarla: non riscriverla, di' all'utente di usare Rollback o di correggerla a mano.
- Scontrino in foto: registra la spesa.
"""


def _eur(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",") + " €"


def expense_card(items: list[dict], errors: list[str], shared_with: str) -> str:
    lines = ["💸 Spese"]
    for it in items:
        total = Decimal(it["personal_eur"]) + Decimal(it["shared_eur"])
        shared = f"{shared_with} sì ({_eur(Decimal(it['shared_eur']))})" if it["shared"] else f"{shared_with} no"
        lines.append(f"• {it['description']} — {it['amount']} {it['currency']} = {_eur(total)} · "
                     f"{it['category']} · {cards.short_date(date.fromisoformat(it['date']))} · {shared}")
    return cards.fit("\n".join(lines + cards.errors(errors)))


class ExpensesModule:
    key = "exp"
    prompt = PROMPT
    diary = True
    write_field = "spese"
    write_schema = obj({
        "descrizione": {"type": "string"}, "importo": {"type": "string", "description": "es. 120.50"},
        "valuta": {"type": "string", "description": "codice ISO, es. EUR"}, "data": DATE,
        "categoria": {"type": "string", "description": "chiave della categoria delle spese"},
        "quota_condivisa": {"type": "boolean", "description": "spesa divisa a metà"}})

    def __init__(self, client: ExpensesClient, today: Callable[[], date], shared_with: str):
        self.client, self.today = client, today
        self.shared_with = shared_with  # nome di chi divide le spese (dal servizio spese)

    def tools(self) -> list[Tool]:
        def spese_mese(a):
            s = self.client.month(int(a["anno"]), int(a["mese"]))
            return {"righe": s["rows"], "totali": s["totals"], "totale": s["total"],
                    "quota_condivisa": s["shared"], "quota_condivisa_totale": s["shared_total"]}

        return [Tool("spese_mese", "Spese di un mese dal foglio: righe (giorno, descrizione, categoria, EUR), totali "
                     "per categoria, totale e quota condivisa.",
                     obj({"anno": {"type": "integer"}, "mese": {"type": "integer", "minimum": 1, "maximum": 12}}),
                     spese_mese)]

    def context(self, message: str) -> str:
        """Categorie e regole dal servizio spese. Se non risponde il turno va avanti, senza spese."""
        try:
            data = self.client.categories()
            text = "Categorie delle spese (chiave: nome): " + "; ".join(f"{k}: {v}" for k, v in data["categories"].items())
            return text + (f"\nRegole per le categorie: {data['hints']}" if data.get("hints") else "")
        except Exception:
            return "Spese non disponibili adesso: non registrarne, dillo all'utente."

    def prepare(self, raw: list[dict]) -> tuple[list[dict], list[str]]:
        valid, errors = [], []
        for i, s in enumerate(raw):
            try:
                valid.append({"date": date.fromisoformat(s["data"]).isoformat(), "description": str(s["descrizione"]),
                              "amount": str(s["importo"]), "currency": str(s["valuta"]).upper(),
                              "shared": bool(s.get("quota_condivisa", False)), "category": str(s["categoria"])})
            except Exception as e:
                errors.append(f"spesa {i + 1}: dati mancanti o non validi ({e})")
        items = []
        if valid:
            try:
                items, prep_errors = self.client.prepare(valid, self.today())
                errors += prep_errors
            except Exception as e:  # le spese non passano, ma le voci degli altri moduli sì
                errors.append(f"spese non registrate: servizio spese non disponibile ({e})")
        return items, errors

    def write(self, items: list[dict]) -> list[Result]:
        self.client.commit(items)
        return [(i["description"], True, "ok") for i in items]

    def card(self, items, results, errors) -> str:
        return cards.fit(expense_card(items, errors, self.shared_with), "\n\n✅ Scritte sul foglio.")

    def undo_items(self, items: list[dict]) -> list[dict]:
        return items

    def rollback(self, undo: list[dict]) -> list[Result]:
        self.client.remove(undo)
        return []

    def expired(self, undo: list) -> None:
        pass

    def hint(self, error: Exception) -> str:
        # Solo il foglio occupato garantisce che non sia cambiato nulla: altrimenti (es. timeout di rete dopo
        # che il servizio spese ha applicato la modifica) riprovare alla cieca è rischioso.
        return "Riprova tra poco." if self.retryable(error) else "Controlla il foglio prima di riprovare."

    def retryable(self, error: Exception) -> bool:
        return isinstance(error, TimeoutError)
