"""Strumenti dell'agente, neutri rispetto al fornitore. Non scrivono: leggono o preparano le modifiche, che il bot salva a fine turno (tranne imposta_fuso)."""
import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable

from colf.chat.expenses import ExpensesClient
from colf.chat.pillars import TABLE, PillarsChange, PillarsClient, validate
from colf.chat.providers.base import ToolSpec
from colf.chat.state import ChatState

PILLARS = ["sonno", "mente", "forza", "alimentazione", "cardio"]
DAY_FIELDS = ["in_viaggio", "sleep", "mood", "stimulated", "exercises", "meals", "shakes", "drinks", "junk", "ua",
              "walk", "activities"]


@dataclass
class AgentDeps:
    expenses: ExpensesClient
    pillars: PillarsClient
    state: ChatState
    now: Callable[[], datetime]


@dataclass
class Proposals:
    expenses: list[dict] | None = None
    expense_errors: list[str] = field(default_factory=list)
    pillars: list[dict] | None = None
    pillars_errors: list[str] = field(default_factory=list)
    called: list[str] = field(default_factory=list)  # nomi degli strumenti chiamati, per il registro


def _date(value) -> date:
    try:
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"data non valida: {value!r} (serve AAAA-MM-GG)") from None


def _compact_day(day: dict) -> dict:
    """Giorno di Pillars senza elenchi completi di parole/drink/beveroni: solo ciò che è stato registrato."""
    names = {w["id"]: w["name"] for w in day.get("words", [])}
    out = {k: day[k] for k in ["date", *DAY_FIELDS] if k in day}
    if "mood" in out:
        out["mood"] = [{"id": i, "name": names.get(i)} for i in out["mood"]]
    for k in ("shakes", "drinks"):
        if k in out:
            out[k] = [{key: i[key] for key in ("id", "name", "ml", "protein", "count") if key in i} for i in out[k] if i.get("count")]
    if "exercises" in out:
        out["exercises"] = [e for e in out["exercises"] if not isinstance(e, dict) or e.get("done", True)]
    return out


def _items(settings: dict) -> dict:
    keep = ("id", "name", "ml", "protein", "archived")
    return {k: [{f: i[f] for f in keep if f in i} for i in settings.get(k, [])]
            for k in ("words", "exercises", "shakes", "drinks")}


def pillars_context(pillars: PillarsClient, today: date) -> dict:
    """ID e giorno di oggi, da mettere nel prompt: per registrare non serve leggere nulla."""
    items = _items(pillars.settings(today))
    return {"voci": {k: [i for i in v if not i.get("archived")] for k, v in items.items()},
            "oggi": _compact_day(pillars.day(today, today))}


def _strip(o):
    """Senza ID, colori e righe per giorno (i giorni si leggono con pillars_giorni)."""
    if isinstance(o, list):
        return [_strip(x) for x in o]
    if isinstance(o, dict):
        return {k: _strip(v) for k, v in o.items() if k not in ("id", "color") and not (k == "days" and isinstance(v, list))}
    return o


def _compact_pillar(view: dict) -> dict:
    """Dettaglio di un pilastro: punteggi settimanali e mensili, ultime due settimane, avvisi e medie."""
    out = {k: view[k] for k in ("weekly", "monthly") if k in view}
    out["weeks"] = view.get("weeks", [])[-2:]  # la settimana in corso è l'ultima
    out.update({k: v for k, v in view.items() if k.startswith(("alerts", "averages"))})
    return _strip(out)


def _obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required if required is not None else list(props)}


DATE = {"type": "string", "description": "data ISO AAAA-MM-GG"}


def build_tools(deps: AgentDeps, proposals: Proposals) -> list[ToolSpec]:
    def today() -> date:
        return deps.state.today(deps.now())

    def spese_mese(a):
        s = deps.expenses.month(int(a["anno"]), int(a["mese"]))
        return {"righe": s["rows"], "totali": s["totals"], "totale": s["total"],
                "quota_condivisa": s["shared"], "quota_condivisa_totale": s["shared_total"]}

    def pillars_giorno(a):
        return _compact_day(deps.pillars.day(_date(a["data"]), today()))

    def pillars_giorni(a):
        campi = [c for c in a.get("campi") or DAY_FIELDS if c in DAY_FIELDS]
        days = deps.pillars.days(_date(a["da"]), _date(a["a"]), today())["days"]
        return {"giorni": [{k: v for k, v in _compact_day(d).items() if k == "date" or k in campi} for d in days]}

    def pillars_riassunto(a):
        return deps.pillars.summary(a["periodo"], _date(a["rif"]), today())

    def pillars_pilastro(a):
        return _compact_pillar(deps.pillars.pillar(a["nome"], today()))

    def pillars_impostazioni(a):
        s = deps.pillars.settings(today())
        return {"start_date": s.get("start_date"), **_items(s), "guidelines": s.get("guidelines", {}).get("values")}

    def proponi_spese(a):
        valid, errors = [], []
        for i, s in enumerate(a["spese"]):
            try:
                valid.append({"date": _date(s["data"]).isoformat(), "description": str(s["descrizione"]),
                              "amount": str(s["importo"]), "currency": str(s["valuta"]).upper(),
                              "shared": bool(s.get("quota_condivisa", False)), "category": str(s["categoria"])})
            except Exception as e:
                errors.append(f"spesa {i + 1}: dati mancanti o non validi ({e})")
        items = []
        if valid:
            try:
                items, prep_errors = deps.expenses.prepare(valid, today())
                errors += prep_errors
            except Exception as e:  # le spese non passano, ma le modifiche Pillars dello stesso messaggio sì
                errors.append(f"spese non registrate: servizio spese non disponibile ({e})")
        if items:
            proposals.expenses = items
        proposals.expense_errors = errors
        shown = [{**{k: v for k, v in it.items() if k != "shared_eur"}, "quota_condivisa_eur": it["shared_eur"]}
                 for it in items]
        return {"spese": shown, "errori": errors}

    def proponi_pillars(a):
        changes, errors = [], []
        for i, m in enumerate(a["modifiche"]):
            if m.get("tipo") not in TABLE:
                errors.append(f"modifica {i + 1}: tipo sconosciuto {m.get('tipo')!r}")
                continue
            try:
                changes.append(PillarsChange(m["tipo"], _date(m["data"]), dict(m.get("dati") or {})))
            except Exception as e:
                errors.append(f"modifica {i + 1}: dati mancanti o non validi ({e})")
        entries, val_errors = validate(changes, deps.pillars, today()) if changes else ([], [])
        errors += val_errors
        if entries:
            proposals.pillars = entries
        proposals.pillars_errors = errors
        return {"modifiche": [e["label"] for e in entries], "errori": errors}

    def registra(a):
        out = {"errori": []}
        for key, fn in (("spese", proponi_spese), ("modifiche", proponi_pillars)):
            if a.get(key):
                result = fn(a)
                out[key], out["errori"] = result[key], out["errori"] + result["errori"]
        if len(out) == 1:
            out["errori"].append("niente da registrare")
        return out

    def imposta_fuso(a):
        deps.state.set_tz(a["fuso"])
        return {"fuso": a["fuso"], "oggi": today().isoformat()}

    def spec(name, description, schema, fn, final=False) -> ToolSpec:
        async def handler(args: dict) -> dict:
            proposals.called.append(name)
            try:  # le chiamate sotto sono bloccanti (HTTP, Sheets): fuori dal loop
                return await asyncio.to_thread(fn, args or {})
            except Exception as e:  # mai sollevare verso il modello: l'errore torna come risultato
                return {"errore": f"{name} non riuscito: {e}"}
        return ToolSpec(name, description, schema, handler, final)

    change_kinds = sorted(TABLE)
    return [
        spec("spese_mese", "Spese di un mese dal foglio: righe (giorno, descrizione, categoria, EUR), totali per "
             "categoria, totale e quota condivisa.",
             _obj({"anno": {"type": "integer"}, "mese": {"type": "integer", "minimum": 1, "maximum": 12}}), spese_mese),
        spec("pillars_giorno", "Un giorno di Pillars con ciò che è registrato (ID di pasti e attività inclusi).",
             _obj({"data": DATE}), pillars_giorno),
        spec("pillars_giorni", "Più giorni di Pillars (max 92), solo i campi richiesti.",
             _obj({"da": DATE, "a": DATE, "campi": {"type": "array", "items": {"type": "string", "enum": DAY_FIELDS}}}),
             pillars_giorni),
        spec("pillars_riassunto", "Riassunto di Pillars per settimana o mese contenente la data rif.",
             _obj({"periodo": {"type": "string", "enum": ["week", "month"]}, "rif": DATE}), pillars_riassunto),
        spec("pillars_pilastro", "Andamento di un pilastro di Pillars.",
             _obj({"nome": {"type": "string", "enum": PILLARS}}), pillars_pilastro),
        spec("pillars_impostazioni", "Parole dell'umore, esercizi, beveroni, drink (con ID) e linee guida.",
             _obj({}), pillars_impostazioni),
        spec("registra", "Salva subito spese e modifiche a Pillars. Una sola chiamata con tutto quello che c'è nel "
             "messaggio. Per i conteggi indica sempre il valore finale.",
             _obj({"spese": {"type": "array", "items": _obj({
                 "descrizione": {"type": "string"}, "importo": {"type": "string", "description": "es. 120.50"},
                 "valuta": {"type": "string", "description": "codice ISO, es. EUR"}, "data": DATE,
                 "categoria": {"type": "string", "description": "chiave della categoria delle spese"},
                 "quota_condivisa": {"type": "boolean", "description": "spesa divisa a metà"}})},
                 "modifiche": {"type": "array", "items": _obj({
                     "tipo": {"type": "string", "enum": change_kinds}, "data": DATE,
                     "dati": {"type": "object", "description": "corpo dell'endpoint di Pillars per quel tipo"}})}},
                  required=[]),
             registra, final=True),
        spec("imposta_fuso", "Imposta subito il fuso orario corrente (nome IANA, es. UTC).",
             _obj({"fuso": {"type": "string"}}), imposta_fuso),
    ]
