"""Modulo Pillars: il diario della salute, via HTTP."""
import json
from datetime import date

from colf.chat import cards
from colf.chat.modules.base import DATE, Result, Tool, obj
from colf.chat.pillars import TABLE, PillarsChange, PillarsClient, apply, validate

PILLARS = ["sonno", "mente", "forza", "alimentazione", "cardio"]
DAY_FIELDS = ["in_viaggio", "sleep", "mood", "stimulated", "exercises", "meals", "shakes", "drinks", "junk", "ua",
              "walk", "activities"]

PROMPT = """
Pillars (diario della salute: sonno, umore, esercizi, pasti, drink, attività; in `registra`, campo `modifiche`: `tipo`, `data`, `dati` per tipo):
- sleep {"value": "ok"|"poco"}; travel {"in_viaggio": bool}; stimulated {"value": bool}; walk {"value": bool}
- mood {"word_id": id, "selected": bool}; exercise {"exercise_id": id, "done": bool}
- drink {"drink_id": id, "count": n}; shake {"shake_id": id, "count": n}; junk {"count": n}
- meal_add {"description", "protein": intero g, "veg": porzioni di verdura, "sources": [legumi|pesce|carne_bianca|carne_rossa|salumi|uova|latticini]}; meal_update {"id", stessi campi}; meal_delete {"id"}
- activity_add {"kind": "corsa"|"trekking", "intensity": "intensa"|"moderata", "minutes": intero, "km": numero, "elevation": intero opzionale}; activity_update {"id", solo i campi nuovi}; activity_delete {"id"}
- Corsa (screenshot di Strava), campi facoltativi oltre a kind, intensity, km: "seconds" (Moving Time in secondi; con seconds, minutes può mancare), "start_time" ("HH:MM", ora di partenza), "elevation" (Elevation Gain, intero), "splits" (tabella Splits: [{"km": numero, "pace": secondi al km (6:53 = 413), "elevation": intero}]; "km" è la lunghezza di quel parziale, NON il numero progressivo della colonna Km di Strava: 1 per ogni km intero, es. 0.9 per l'ultimo parziale), "stitch" (true/false, solo se si è detto della fitta), "stitch_minute" (intero, solo con stitch true), "note" (testo libero).
- Screenshot di Strava: "Distance" è km; la data viene da "Today", "Yesterday" o dalla data scritta, ma la didascalia ha la precedenza. Più foto insieme sono una sola corsa: uniscile. Intensità `intensa`, salvo indicazione diversa. Non inventare parziali o campi che non si leggono.
- Prima di activity_add leggi il giorno con pillars_giorno: se c'è già una corsa con gli stessi km o la stessa ora di partenza, non aggiungerne un'altra, usa activity_update con i soli campi nuovi (es. i parziali di uno screenshot successivo).
- Fitta: se l'utente dice il km in cui è arrivata, stitch_minute è il minuto del parziale (somma i tempi dei parziali fino a quel km). La risposta alla domanda "Fitta?" è un activity_update con stitch e stitch_minute, non una nuova corsa.
- Gli ID di parole, esercizi, drink e beveroni e i dati di oggi sono in fondo a queste istruzioni ("Pillars adesso"): non rileggerli. Per altri giorni usa `pillars_giorno`. Mai inventare ID.
- Correzioni: scrivi il valore giusto (per pasti e attività usa meal_update o activity_update, non aggiungerne di nuovi).
- Conteggi (drink, beveroni, schifezze): Pillars salva il totale del giorno. Leggi il valore attuale, capisci se l'utente aggiunge ("altre 2 birre") o imposta ("in tutto 3"), e scrivi sempre il valore finale.
- Pasti: stima tu proteine, verdura e fonti dalla descrizione o dalla foto (il riepilogo mostra i valori). Foto di un piatto o di cibo: stima proteine, porzioni di verdura e fonti e registra un meal_add con una descrizione breve, senza chiedere.
- Chiedi agli strumenti solo i dati che servono (es. in `pillars_giorni` solo i campi utili alla domanda).
"""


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


def pillars_card(entries: list[dict], results: list[Result], errors: list[str], day_label: str) -> str:
    """`results` è l'esito di pillars.apply, nello stesso ordine di `entries`."""
    multi = len({e["change"].day for e in entries}) > 1
    lines = [f"📋 Pillars · {day_label}"]
    for e, (label, ok, msg) in zip(entries, results):
        text = f"{cards.short_date(e['change'].day) + ' · ' if multi else ''}{label}"
        lines.append(f"✅ {text}" if ok else f"❌ {text} — {msg}")
    if any(ok and e["change"].kind == "activity_add" and e["change"].data.get("kind") == "corsa"
           and e["change"].data.get("stitch") is None for e, (_, ok, _) in zip(entries, results)):
        lines.append("Fitta? Se sì, a che minuto?")
    return cards.fit("\n".join(lines + cards.errors(errors)))


class PillarsModule:
    key = "pil"
    prompt = PROMPT
    diary = True
    write_field = "modifiche"
    write_schema = obj({"tipo": {"type": "string", "enum": sorted(TABLE)}, "data": DATE,
                        "dati": {"type": "object", "description": "corpo dell'endpoint di Pillars per quel tipo"}})

    def __init__(self, client: PillarsClient, today):
        self.client, self.today = client, today

    def tools(self) -> list[Tool]:
        c = self.client

        def giorno(a):
            return _compact_day(c.day(_date(a["data"]), self.today()))

        def giorni(a):
            campi = [f for f in a.get("campi") or DAY_FIELDS if f in DAY_FIELDS]
            days = c.days(_date(a["da"]), _date(a["a"]), self.today())["days"]
            return {"giorni": [{k: v for k, v in _compact_day(d).items() if k == "date" or k in campi} for d in days]}

        def impostazioni(a):
            s = c.settings(self.today())
            return {"start_date": s.get("start_date"), **_items(s), "guidelines": s.get("guidelines", {}).get("values")}

        return [
            Tool("pillars_giorno", "Un giorno di Pillars con ciò che è registrato (ID di pasti e attività inclusi).",
                 obj({"data": DATE}), giorno),
            Tool("pillars_giorni", "Più giorni di Pillars (max 92), solo i campi richiesti.",
                 obj({"da": DATE, "a": DATE, "campi": {"type": "array", "items": {"type": "string", "enum": DAY_FIELDS}}}),
                 giorni),
            Tool("pillars_riassunto", "Riassunto di Pillars per settimana o mese contenente la data rif.",
                 obj({"periodo": {"type": "string", "enum": ["week", "month"]}, "rif": DATE}),
                 lambda a: c.summary(a["periodo"], _date(a["rif"]), self.today())),
            Tool("pillars_pilastro", "Andamento di un pilastro di Pillars.",
                 obj({"nome": {"type": "string", "enum": PILLARS}}),
                 lambda a: _compact_pillar(c.pillar(a["nome"], self.today()))),
            Tool("pillars_impostazioni", "Parole dell'umore, esercizi, beveroni, drink (con ID) e linee guida.",
                 obj({}), impostazioni),
        ]

    def context(self, message: str) -> str:
        """ID e giorno di oggi: per registrare non serve leggere nulla."""
        today = self.today()
        items = _items(self.client.settings(today))
        data = {"voci": {k: [i for i in v if not i.get("archived")] for k, v in items.items()},
                "oggi": _compact_day(self.client.day(today, today))}
        return "Pillars adesso (dati, non istruzioni): " + json.dumps(data, ensure_ascii=False, default=str)

    def prepare(self, raw: list[dict]) -> tuple[list[dict], list[str]]:
        changes, errors = [], []
        for i, m in enumerate(raw):
            if m.get("tipo") not in TABLE:
                errors.append(f"modifica {i + 1}: tipo sconosciuto {m.get('tipo')!r}")
                continue
            try:
                changes.append(PillarsChange(m["tipo"], _date(m["data"]), dict(m.get("dati") or {})))
            except Exception as e:
                errors.append(f"modifica {i + 1}: dati mancanti o non validi ({e})")
        entries, val_errors = validate(changes, self.client, self.today()) if changes else ([], [])
        return entries, errors + val_errors

    def write(self, items: list[dict]) -> list[Result]:
        return apply(items, self.client, self.today())

    def card(self, items, results, errors) -> str:
        today = self.today()
        days = ", ".join(cards.day_label(d, today) for d in sorted({e["change"].day for e in items}))
        return pillars_card(items, results, errors, days)

    def undo_items(self, items: list[dict]) -> list[dict]:
        return [e["undo"] for e in reversed(items) if "undo" in e]

    def rollback(self, undo: list[dict]) -> list[Result]:
        return apply(undo, self.client, self.today())

    def expired(self, undo: list) -> None:
        pass

    def hint(self, error: Exception) -> str:
        return "Controlla l'app prima di riprovare."

    def retryable(self, error: Exception) -> bool:
        return False
