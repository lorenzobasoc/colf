"""Client di Pillars e modifiche validate/applicate per la chat (nessun import di fornitori LLM o Telegram)."""
import logging
from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Callable, Literal

from colf.http import json_client

log = logging.getLogger(__name__)

Kind = Literal["sleep", "travel", "mood", "stimulated", "exercise", "meal_add", "meal_update", "meal_delete",
               "shake", "drink", "junk", "walk", "activity_add", "activity_update", "activity_delete"]

# kind -> (metodo, percorso dopo /api/day/{day}, mette l'id nel percorso, corpo con today)
TABLE = {
    "sleep": ("PUT", "/sleep", False), "travel": ("PUT", "/travel", False),
    "mood": ("PUT", "/mood", False), "stimulated": ("PUT", "/stimulated", False),
    "exercise": ("PUT", "/exercise", False), "meal_add": ("POST", "/meals", False),
    "meal_update": ("PUT", "/meals", True), "meal_delete": ("DELETE", "/meals", True),
    "shake": ("PUT", "/shake", False), "drink": ("PUT", "/drink", False),
    "junk": ("PUT", "/junk", False), "walk": ("PUT", "/walk", False),
    "activity_add": ("POST", "/activities", False), "activity_update": ("PUT", "/activities", True),
    "activity_delete": ("DELETE", "/activities", True),
}
COUNTED = {"shake": "shakes", "drink": "drinks"}  # kind -> chiave del giorno e delle impostazioni
INTS = ("protein", "count", "minutes", "elevation", "seconds", "stitch_minute")  # StrictInt in Pillars: 30.0 darebbe 422


class PillarsClient:
    def __init__(self, request: Callable):
        self.request = request

    @classmethod
    def from_env(cls, url: str, token: str) -> "PillarsClient":
        return cls(json_client(url.rstrip("/"), {"Authorization": f"Bearer {token}"}, error_detail=True))

    def day(self, d: date, today: date) -> dict:
        return self.request("GET", f"/api/day/{d}?today={today}")

    def days(self, start: date, end: date, today: date) -> dict:
        return self.request("GET", f"/api/days?from={start}&to={end}&today={today}")

    def settings(self, today: date) -> dict:
        return self.request("GET", f"/api/settings?today={today}")

    def summary(self, period: str, ref: date, today: date) -> dict:
        return self.request("GET", f"/api/summary?period={period}&ref={ref}&today={today}")

    def pillar(self, name: str, today: date) -> dict:
        return self.request("GET", f"/api/pillars/{name}?today={today}")

    def send(self, method: str, path: str, body: dict | None) -> dict:
        return self.request(method, path, body)


@dataclass(frozen=True)
class PillarsChange:
    kind: Kind
    day: date
    data: dict


def _name(items: list[dict], item_id) -> dict | None:
    return next((i for i in items if i["id"] == item_id), None)


def _count(day: dict, kind: str, item_id) -> int:
    item = _name(day[COUNTED[kind]], item_id)
    return item["count"] if item else 0


def _clock(seconds: float) -> str:
    h, rest = divmod(round(seconds), 3600)
    m, s = divmod(rest, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _activity_text(a: dict) -> str:
    """Corsa: `Corsa 4,93 km · 27:46 · 5:38/km · 22 m · fitta al 21'` più i parziali; altro: come prima."""
    if a["kind"] != "corsa":
        return f"{a['kind']} {a['minutes']} min, {a['km']} km"
    parts = [f"Corsa {a['km']:g} km".replace(".", ","),
             _clock(a["seconds"]) if a.get("seconds") else f"{a['minutes']} min"]
    if a.get("km") and (a.get("seconds") or a.get("minutes")):
        total = a.get("seconds") or a["minutes"] * 60
        parts.append(f"{_clock(total / a['km'])}/km")
    if a.get("elevation") is not None:
        parts.append(f"{a['elevation']} m")
    if a.get("stitch") is True:
        parts.append(f"fitta al {a['stitch_minute']}'" if a.get("stitch_minute") else "fitta")
    elif a.get("stitch") is False:
        parts.append("senza fitta")
    text = " · ".join(parts)
    if a.get("splits"):
        text += "\n  Parziali: " + " ".join(_clock(s["pace"]) for s in a["splits"])
    return text


def _check_ids(c: PillarsChange, settings: dict, day: dict) -> tuple[str | None, Any, str]:
    """-> (errore, valore attuale, etichetta)."""
    k, d = c.kind, c.data
    if k == "sleep":
        return None, day["sleep"], f"😴 Sonno: {d['value']}"
    if k == "travel":
        return None, day.get("in_viaggio"), f"✈️ In viaggio: {'sì' if d['in_viaggio'] else 'no'}"
    if k == "stimulated":
        return None, day.get("stimulated"), f"🧠 Stimoli: {'sì' if d['value'] else 'no'}"
    if k == "walk":
        return None, day.get("walk"), f"🚶 Camminata: {'sì' if d['value'] else 'no'}"
    if k == "junk":
        return None, day["junk"], f"🍟 Junk food: da {day['junk']} a {d['count']}"
    if k == "mood":
        w = _name(settings["words"], d["word_id"])
        if not w or (w["archived"] and d["selected"]):
            return "parola dell'umore non valida o archiviata", None, ""
        return None, d["word_id"] in day["mood"], f"🙂 Umore {w['name']}: {'sì' if d['selected'] else 'no'}"
    if k == "exercise":
        e = _name(settings["exercises"], d["exercise_id"])
        if not e or (e["archived"] and d["done"]):
            return "esercizio non valido o archiviato", None, ""
        cur = (_name(day["exercises"], d["exercise_id"]) or {}).get("done")
        return None, cur, f"💪 {e['name']}: {'fatto' if d['done'] else 'non fatto'}"
    if k in COUNTED:
        item = _name(settings[COUNTED[k]], d[f"{k}_id"])
        before = _count(day, k, d[f"{k}_id"]) if item else 0
        if not item or (item["archived"] and d["count"] > before):
            return f"{k} non valido o archiviato", None, ""
        icon = "🍺" if k == "drink" else "🥤"
        extra = f" {item['ml']} ml" if k == "drink" else ""
        return None, before, f"{icon} {item['name']}{extra}: da {before} a {d['count']}"
    if k == "meal_add" or k == "meal_update":
        veg = d["veg"]
        veg = int(veg) if float(veg).is_integer() else veg
        label = f"{d['description']} · {d['protein']} g proteine · {veg} {'verdura' if veg == 1 else 'verdure'}"
        if k == "meal_update":
            m = _name(day["meals"], d["id"])
            return (None, m, f"🍽️ Pasto modificato: {label}") if m else ("pasto non presente in quel giorno", None, "")
        return None, None, f"🍽️ Pasto: {label}"
    if k == "meal_delete":
        m = _name(day["meals"], d["id"])
        return (None, m, f"🗑️ Pasto eliminato: {m['description']}") if m else ("pasto non presente in quel giorno", None, "")
    # activity_*
    if k == "activity_add":
        return None, None, f"🏃 {_activity_text(d)}"
    a = _name(day["activities"], d["id"])
    if not a:
        return "attività non presente in quel giorno", None, ""
    if k == "activity_delete":
        return None, a, f"🗑️ Attività eliminata: {_activity_text(a)}"
    merged = {**a, **d}  # un aggiornamento parziale: il resto è com'era
    if "minutes" in d and "seconds" not in d:
        merged["seconds"] = None  # Pillars azzera i secondi se i minuti non tornano
    return None, a, f"🏃 Attività modificata: {_activity_text(merged)}"


def validate(changes: list[PillarsChange], client: PillarsClient, today: date) -> tuple[list[dict], list[str]]:
    entries, errors = [], []
    settings = client.settings(today)
    days: dict[date, dict] = {}
    for c in changes:
        name = f"{c.kind} {c.day}"
        if c.day > today:
            errors.append(f"{name}: giorno nel futuro")
            continue
        if c.day < date.fromisoformat(settings["start_date"]):
            errors.append(f"{name}: giorno prima dell'inizio")
            continue
        floats = {k: v for k, v in c.data.items() if k in INTS and isinstance(v, float)}
        bad = [k for k, v in floats.items() if not v.is_integer()]
        if bad:
            errors.append(f"{name}: {', '.join(bad)} deve essere un numero intero")
            continue
        c = replace(c, data={**c.data, **{k: int(v) for k, v in floats.items()}})
        try:
            if c.day not in days:
                days[c.day] = client.day(c.day, today)
            error, before, label = _check_ids(c, settings, days[c.day])
        except (KeyError, TypeError, ValueError) as exc:
            errors.append(f"{name}: dati mancanti o non validi ({exc})")
            continue
        except RuntimeError as exc:
            errors.append(f"{name}: lettura del giorno fallita ({exc})")
            continue
        if error:
            errors.append(f"{name}: {error}")
        else:
            entries.append({"change": c, "label": label, "before": before})
    return entries, errors


MEAL = ("description", "protein", "veg", "sources")
ACTIVITY = ("kind", "intensity", "minutes", "km", "elevation", "seconds", "start_time", "splits", "stitch",
            "stitch_minute", "note")


def _inverse(entry: dict, after: dict) -> dict:
    """Voce che annulla `entry` (già scritta); `after` è il giorno restituito da Pillars dopo la scrittura."""
    c, before = entry["change"], entry["before"]
    k, d = c.kind, c.data
    new_before = None
    if k in ("sleep", "stimulated", "walk"):
        data = {"value": before}
    elif k == "travel":
        data = {"in_viaggio": before}
    elif k == "mood":
        data = {"word_id": d["word_id"], "selected": before}
    elif k == "exercise":
        data = {"exercise_id": d["exercise_id"], "done": bool(before)}
    elif k == "junk" or k in COUNTED:
        data = {**d, "count": before}
        new_before = d["count"]  # se nel frattempo è cambiato ancora, apply() non lo sovrascrive
    elif k in ("meal_add", "activity_add"):
        items = after["meals" if k == "meal_add" else "activities"]
        k, data = k.replace("_add", "_delete"), {"id": max(i["id"] for i in items)}  # l'ultimo creato
    else:  # modifica o eliminazione di un pasto o di un'attività: si ripristina com'era
        fields = MEAL if k.startswith("meal") else ACTIVITY
        data = {f: before.get(f) for f in fields}
        if k.endswith("_delete"):
            k = k.replace("_delete", "_add")  # torna con un id nuovo
        else:
            data["id"] = d["id"]
    return {"change": PillarsChange(k, c.day, data), "label": entry["label"], "before": new_before, "inverse": True}


def _send(c: PillarsChange, client: PillarsClient, today: date) -> dict:
    method, suffix, with_id = TABLE[c.kind]
    path = f"/api/day/{c.day}{suffix}"
    body = {k: v for k, v in c.data.items() if k != "id"}
    if with_id:
        path += f"/{c.data['id']}"
    if method == "DELETE":
        return client.send(method, f"{path}?today={today}", None)
    return client.send(method, path, {**body, "today": today.isoformat()})


def apply(entries: list[dict], client: PillarsClient, today: date) -> list[tuple[str, bool, str]]:
    """Scrive le voci; a quelle riuscite aggiunge `undo`, la voce che le annulla."""
    results = []
    for e in entries:
        c, label = e["change"], e["label"]
        try:
            if c.kind in COUNTED or c.kind == "junk":
                day = client.day(c.day, today)
                now = day["junk"] if c.kind == "junk" else _count(day, c.kind, c.data[f"{c.kind}_id"])
                if now != e["before"]:
                    results.append((label, False, "cambiato nel frattempo, non scritto"))
                    continue
            after = _send(c, client, today)
        except Exception as error:  # una voce in errore non ferma le altre
            results.append((label, False, str(error)))
            continue
        results.append((label, True, "ok"))
        if e.get("inverse"):  # un rollback non si annulla
            continue
        try:
            e["undo"] = _inverse(e, after)
        except (KeyError, TypeError, ValueError):  # scritta, ma senza dati per annullarla
            log.warning("rollback non disponibile per %s %s", c.kind, c.day, exc_info=True)
    return results
