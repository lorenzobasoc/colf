from datetime import date

from colf.chat import cards
from colf.chat.modules.expenses import expense_card
from colf.chat.modules.pillars import pillars_card
from colf.chat.pillars import PillarsChange

ITEM = {"date": "2026-12-08", "description": "cena", "category": "Food label", "personal_eur": "2.75",
        "shared_eur": "2.75", "shared": True, "amount": "200", "currency": "USD"}


def entry(label, day=date(2026, 12, 8)):
    return {"change": PillarsChange("drink", day, {"drink_id": 1, "count": 3}), "label": label, "before": 1}


def test_cards_render_amounts_and_from_to():
    exp = expense_card([ITEM, {**ITEM, "description": "taxi", "shared": False, "shared_eur": "0.00",
                                     "personal_eur": "1.30", "amount": "50"}], ["pizza (2026-12-11): data nel futuro"],
                             "Alex")
    assert exp.startswith("💸 Spese")
    assert "cena" in exp and "200 USD" in exp and "5,50 €" in exp and "Alex sì (2,75 €)" in exp
    assert "taxi" in exp and "1,30 €" in exp and "Alex no" in exp and "Food label" in exp and "mar 8 dic" in exp
    assert "data nel futuro" in exp
    pil = pillars_card([entry("a")], [("a", True, "ok")], [], "ieri, mar 8 dic")
    assert pil.startswith("📋 Pillars · ieri, mar 8 dic") and "✅ a" in pil
    multi = pillars_card([entry("a"), entry("b", date(2026, 12, 9))],
                               [("a", True, "ok"), ("b", False, "cambiato nel frattempo")], ["x: errore"], "mar 8 dic")
    assert "✅ mar 8 dic · a" in multi and "❌ mer 9 dic · b — cambiato nel frattempo" in multi and "x: errore" in multi
    kb = cards.undo_keyboard("exp", "tok")
    assert [b.callback_data for b in kb.inline_keyboard[0]] == ["exp:undo:tok"]
    assert cards.day_label(date(2026, 12, 9), date(2026, 12, 9)) == "oggi, mer 9 dic"
    assert cards.day_label(date(2026, 12, 8), date(2026, 12, 9)) == "ieri, mar 8 dic"
    assert cards.day_label(date(2026, 12, 1), date(2026, 12, 9)) == "mar 1 dic"
