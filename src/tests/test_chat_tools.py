import json
from datetime import datetime, timezone
from decimal import Decimal

import pytest

from colf.chat.pillars import PillarsClient
from colf.chat.state import ChatState
from colf.chat.modules.expenses import ExpensesModule
from colf.chat.modules.pillars import PillarsModule
from colf.chat.tools import AgentDeps, Proposals, build_tools

from test_chat_pillars import SETTINGS, day_json

pytestmark = pytest.mark.anyio
# 2026-12-09 20:00 UTC = 2026-12-10 10:00 a UTC+14
NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)
CATEGORIES = {"Food": "Food label", "Other": "Other label"}
RATE = Decimal("0.025")  # EUR per unità di valuta, nel finto servizio spese


class Pillars:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, method, path, payload=None):
        self.calls.append(path)
        if self.fail:
            raise RuntimeError("Pillars non raggiungibile")
        if path.startswith("/api/settings"):
            return {**SETTINGS, "today": "x", "guidelines": {"defs": [{"k": 1}], "values": {"base": {"ua": 7}}}}
        if path.startswith("/api/pillars/"):
            return PILLAR_VIEW
        if path.startswith("/api/days"):
            return {"days": [day_json(ua=1.2, words=[{"id": 1, "name": "Sereno"}], mood=[1])]}
        return day_json(words=[{"id": 1, "name": "Sereno"}], mood=[1],
                        shakes=[{"id": 4, "name": "Beverone", "protein": 30, "archived": False, "count": 2},
                                {"id": 8, "name": "Altro", "protein": 20, "archived": False, "count": 0}])


def _point(i):
    return {"start": f"2026-09-{i + 1:02d}", "label": f"S{i}", "score": 70, "color": "green", "travel": False,
            "in_progress": i == 11}


def _week(i):  # forma di mind_detail_view / food_detail_view di Pillars
    return {"start": f"2026-09-{i + 1:02d}", "label": f"S{i}", "in_progress": i == 11, "elapsed": 7, "score": 60,
            "color": "yellow", "stimulated": 3, "ua": 4.2,
            "days": [{"date": "2026-09-01", "words": ["Sereno"], "mood": 1, "stimulated": True, "travel": False}] * 7,
            "words": [{"id": 1, "name": "Sereno", "value": 2, "days": 3, "diff": 1}]}


PILLAR_VIEW = {
    "weekly": [_point(i) for i in range(12)], "monthly": [_point(i) for i in range(12)],
    "weeks": [_week(i) for i in range(12)],
    "months": [{"month": "2026-01", "label": "gen", "days": [{"date": "2026-01-01"}] * 31}] * 12,
    "alerts_week": [{"kind": "binge", "week": "2026-12-08", "day": "2026-12-09"}],
    "averages_week": {"casa": {"protein": 90, "veg": 2}, "viaggio": {"protein": None, "veg": None}},
}


class Expenses:
    """Servizio spese finto (nessuna rete): categorie, un mese e la preparazione come fa money-ledger."""

    def __init__(self, fail=False, prepare_fail=False):
        self.fail, self.prepare_fail = fail, prepare_fail

    def categories(self):
        if self.fail:
            raise OSError("connection refused")
        return {"categories": CATEGORIES, "shared_with": "Alex", "hints": ""}

    def month(self, year, month):
        if self.fail:
            raise OSError("connection refused")
        return {"rows": [{"day": 1, "description": "a", "category": "Food label", "eur": "3.00"}],
                "totals": {"Food label": "3.00"}, "total": "3.00",
                "shared": [{"day": 1, "description": "a", "eur": "1.50"}], "shared_total": "1.50"}

    def prepare(self, expenses, today):
        if self.prepare_fail:
            raise OSError("Nessuna risposta dal servizio spese")
        items, errors = [], []
        for e in expenses:
            name = f"{e['description']} ({e['date']})"
            if e["date"] > today.isoformat():
                errors.append(f"{name}: data nel futuro")
                continue
            eur = Decimal(e["amount"]) * RATE
            personal, shared = (eur / 2, eur / 2) if e["shared"] else (eur, Decimal("0"))
            items.append({"date": e["date"], "description": e["description"], "category": CATEGORIES[e["category"]],
                          "personal_eur": f"{personal:.2f}", "shared_eur": f"{shared:.2f}", "shared": e["shared"],
                          "amount": e["amount"], "currency": e["currency"]})
        return items, errors


def make_deps(tmp_path, req=None, expenses=None):
    state = ChatState(tmp_path / "s.json")
    today = lambda: state.today(NOW)
    modules = [ExpensesModule(expenses or Expenses(), today, "Alex"),
               PillarsModule(PillarsClient(req or Pillars()), today)]
    return AgentDeps(modules, state, lambda: NOW)


def make(tmp_path, fail=False, expenses=None):
    req = Pillars(fail)
    deps = make_deps(tmp_path, req, expenses or Expenses(fail))
    proposals = Proposals()
    tools = {t.name: t for t in build_tools(deps, proposals)}
    return tools, proposals, req, deps


SPESA = {"descrizione": "cena", "importo": "400", "valuta": "USD", "data": "2026-12-09",
         "categoria": "Food", "quota_condivisa": True}


def test_tool_names_and_schemas(tmp_path):
    tools, *_ = make(tmp_path)
    assert set(tools) == {"spese_mese", "pillars_giorno", "pillars_giorni", "pillars_riassunto", "pillars_pilastro",
                          "pillars_impostazioni", "registra", "imposta_fuso"}
    assert all(t.input_schema["type"] == "object" for t in tools.values())


async def test_registra_fills_proposals(tmp_path):
    tools, proposals, *_ = make(tmp_path)
    out = await tools["registra"].handler({"spese": [SPESA, {**SPESA, "data": "2026-12-11"}, {"descrizione": "x"}]})
    exp = proposals.by_module["exp"]
    assert len(exp.items) == 1 and exp.items[0]["shared_eur"] == "5.00"
    assert len(exp.errors) == 2 and len(out["errori"]) == 2 and out["spese"] == 1
    assert "pil" not in proposals.by_module


async def test_both_modules_in_one_call(tmp_path):
    tools, proposals, *_ = make(tmp_path)
    out = await tools["registra"].handler({"spese": [SPESA], "modifiche": [
        {"tipo": "drink", "data": "2026-12-09", "dati": {"drink_id": 2, "count": 3}},
        {"tipo": "sleep", "data": "2026-12-11", "dati": {"value": "poco"}},
        {"tipo": "boh", "data": "2026-12-09", "dati": {}}]})
    pil = proposals.by_module["pil"]
    assert proposals.by_module["exp"].items and len(pil.items) == 1
    assert pil.items[0]["change"].data == {"drink_id": 2, "count": 3}
    assert len(pil.errors) == 2 and out["modifiche"] == 1 and len(out["errori"]) == 2


async def test_registra_nothing_to_write(tmp_path):
    tools, proposals, *_ = make(tmp_path)
    out = await tools["registra"].handler({})
    assert out["errori"] == ["niente da registrare"] and proposals.by_module == {}


async def test_registra_strips_invisible_space(tmp_path):
    tools, proposals, *_ = make(tmp_path)
    await tools["registra"].handler({"spese": [{**SPESA, "descrizione": "cena @\u200bmario"}]})
    assert proposals.by_module["exp"].items[0]["description"] == "cena @mario"


async def test_tools_use_state_today_not_utc(tmp_path):
    tools, _, req, deps = make(tmp_path)
    deps.state.set_tz("Etc/GMT-14")
    await tools["pillars_giorno"].handler({"data": "2026-12-09"})
    assert req.calls[-1] == "/api/day/2026-12-09?today=2026-12-10"  # UTC sarebbe ancora il 9
    out = await tools["imposta_fuso"].handler({"fuso": "UTC"})
    assert out["oggi"] == "2026-12-09" and deps.state.tz.key == "UTC"
    await tools["pillars_giorno"].handler({"data": "2026-12-09"})
    assert req.calls[-1].endswith("today=2026-12-09")


async def test_tool_outputs_minimal(tmp_path):
    tools, *_ = make(tmp_path)
    out = await tools["pillars_giorni"].handler({"da": "2026-12-01", "a": "2026-12-09", "campi": ["sleep", "ua"]})
    assert out == {"giorni": [{"date": "2026-12-09", "sleep": "ok", "ua": 1.2}]}
    day = await tools["pillars_giorno"].handler({"data": "2026-12-09"})
    assert "words" not in day and "today" not in day and day["mood"] == [{"id": 1, "name": "Sereno"}]
    assert day["shakes"] == [{"id": 4, "name": "Beverone", "protein": 30, "count": 2}] and day["drinks"] == [{"id": 2, "name": "Birra", "ml": 330, "count": 1}]
    sett = await tools["pillars_impostazioni"].handler({})
    assert sett["shakes"] == [{"id": 4, "name": "Beverone", "protein": 25, "archived": False}]
    assert "defs" not in json.dumps(sett) and "today" not in sett and sett["guidelines"] == {"base": {"ua": 7}}
    spese = await tools["spese_mese"].handler({"anno": 2026, "mese": 12})
    assert spese["totali"] == {"Food label": "3.00"} and spese["quota_condivisa_totale"] == "1.50"


async def test_errors_returned_not_raised(tmp_path):
    tools, *_ = make(tmp_path, fail=True)
    out = await tools["pillars_giorno"].handler({"data": "2026-12-09"})
    assert "Pillars non raggiungibile" in out["errore"]
    out = await tools["spese_mese"].handler({"anno": 2026, "mese": 12})
    assert "errore" in out
    out = await tools["imposta_fuso"].handler({"fuso": "Marte/Base"})
    assert "errore" in out
    out = await tools["pillars_giorno"].handler({"data": "ieri"})
    assert "errore" in out


async def test_pillar_detail_compact(tmp_path):
    tools, *_ = make(tmp_path)
    out = await tools["pillars_pilastro"].handler({"nome": "mente"})
    assert set(out) == {"weekly", "monthly", "weeks", "alerts_week", "averages_week"}
    assert len(out["weekly"]) == 12 and "color" not in out["weekly"][0]
    assert [w["label"] for w in out["weeks"]] == ["S10", "S11"]
    assert "days" not in out["weeks"][0] and out["weeks"][0]["words"] == [{"name": "Sereno", "value": 2, "days": 3, "diff": 1}]
    assert '"id"' not in json.dumps(out)


async def test_expense_service_down_still_saves_pillars(tmp_path):
    tools, proposals, *_ = make(tmp_path, expenses=Expenses(prepare_fail=True))
    out = await tools["registra"].handler({"spese": [SPESA], "modifiche": [
        {"tipo": "drink", "data": "2026-12-09", "dati": {"drink_id": 2, "count": 3}}]})
    assert proposals.by_module["exp"].items is None and len(proposals.by_module["pil"].items) == 1
    assert any("servizio spese non disponibile" in e for e in out["errori"]) and "errore" not in out


async def test_registra_writes_at_once_and_the_turn_goes_on(tmp_path):
    written = []

    async def write(module, proposal):
        written.append((module.key, proposal.items))
        return "scheda"

    proposals = Proposals()
    tools = {t.name: t for t in build_tools(make_deps(tmp_path), proposals, write)}
    out = await tools["registra"].handler({"spese": [SPESA]})
    assert [k for k, _ in written] == ["exp"] and out["continua"] and out["esito"] == ["scheda"]
    await tools["registra"].handler({"spese": [SPESA]})
    assert len(written) == 2 and proposals.by_module == {}


async def test_registra_leaves_a_closing_write_to_the_end_of_the_turn(tmp_path):
    class Closing:
        key, write_field, write_schema = "mem", "ricordi", {}

        def tools(self):
            return []

        def prepare(self, raw):
            return raw, []

        def closes(self, items):
            return True

    async def write(module, proposal):
        raise AssertionError("va scritta a fine turno")

    deps = make_deps(tmp_path)
    deps.modules.append(Closing())
    proposals = Proposals()
    tools = {t.name: t for t in build_tools(deps, proposals, write)}
    out = await tools["registra"].handler({"ricordi": [{"azione": "dimentica"}]})
    assert "continua" not in out and proposals.by_module["mem"].items
