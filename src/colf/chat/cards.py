"""Schede di riepilogo della chat (testo semplice, senza parse mode)."""
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

DAYS = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]
MONTHS = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
LIMIT = 4096  # massimo di Telegram per messaggio


def short_date(d: date) -> str:
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def day_label(d: date, today: date) -> str:
    rel = {today: "oggi, ", today - timedelta(days=1): "ieri, "}.get(d, "")
    return rel + short_date(d)


def _eur(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",") + " €"


def fit(text: str, suffix: str = "") -> str:
    """Taglia il testo perché, con il suffisso (es. l'esito), stia in un messaggio di Telegram."""
    room = LIMIT - len(suffix)
    return (text if len(text) <= room else text[:room - 1] + "…") + suffix


def _errors(errors: list[str]) -> list[str]:
    return ["", "⚠️ Non fatte:", *(f"• {e}" for e in errors)] if errors else []


def expense_card(items: list[dict], errors: list[str], shared_with: str) -> str:
    lines = ["💸 Spese"]
    for it in items:
        total = Decimal(it["personal_eur"]) + Decimal(it["shared_eur"])
        shared = f"{shared_with} sì ({_eur(Decimal(it['shared_eur']))})" if it["shared"] else f"{shared_with} no"
        lines.append(f"• {it['description']} — {it['amount']} {it['currency']} = {_eur(total)} · "
                     f"{it['category']} · {short_date(date.fromisoformat(it['date']))} · {shared}")
    return fit("\n".join(lines + _errors(errors)))


def pillars_card(entries: list[dict], results: list[tuple[str, bool, str]], errors: list[str], day_label: str) -> str:
    """`results` è l'esito di pillars.apply, nello stesso ordine di `entries`."""
    multi = len({e["change"].day for e in entries}) > 1
    lines = [f"📋 Pillars · {day_label}"]
    for e, (label, ok, msg) in zip(entries, results):
        text = f"{short_date(e['change'].day) + ' · ' if multi else ''}{label}"
        lines.append(f"✅ {text}" if ok else f"❌ {text} — {msg}")
    return fit("\n".join(lines + _errors(errors)))


def undo_keyboard(kind: Literal["exp", "pil"], token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("↩️ Rollback", callback_data=f"{kind}:undo:{token}")]])
