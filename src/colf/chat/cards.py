"""Schede di riepilogo della chat (testo semplice, senza parse mode)."""
from datetime import date, timedelta

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

DAYS = ["lun", "mar", "mer", "gio", "ven", "sab", "dom"]
MONTHS = ["gen", "feb", "mar", "apr", "mag", "giu", "lug", "ago", "set", "ott", "nov", "dic"]
LIMIT = 4096  # massimo di Telegram per messaggio


def short_date(d: date) -> str:
    return f"{DAYS[d.weekday()]} {d.day} {MONTHS[d.month - 1]}"


def day_label(d: date, today: date) -> str:
    rel = {today: "oggi, ", today - timedelta(days=1): "ieri, "}.get(d, "")
    return rel + short_date(d)


def fit(text: str, suffix: str = "") -> str:
    """Taglia il testo perché, con il suffisso (es. l'esito), stia in un messaggio di Telegram."""
    room = LIMIT - len(suffix)
    return (text if len(text) <= room else text[:room - 1] + "…") + suffix


def errors(msgs: list[str]) -> list[str]:
    return ["", "⚠️ Non fatte:", *(f"• {e}" for e in msgs)] if msgs else []


def undo_keyboard(kind: str, token: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("↩️ Rollback", callback_data=f"{kind}:undo:{token}")]])
