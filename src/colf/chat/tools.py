"""Strumenti dell'agente, neutri rispetto al fornitore. Non scrivono: leggono o preparano le modifiche, che il bot salva a fine turno (tranne imposta_fuso).

Gli strumenti di lettura vengono dai moduli (`colf.chat.modules`); qui ci sono solo `registra` e `imposta_fuso`."""
import asyncio
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable

from colf.chat.modules.base import Module, Proposal, obj
from colf.chat.providers.base import ToolSpec
from colf.chat.state import ChatState


@dataclass
class AgentDeps:
    modules: list[Module]
    state: ChatState
    now: Callable[[], datetime]


@dataclass
class Proposals:
    by_module: dict[str, Proposal] = field(default_factory=dict)  # chiave del modulo -> proposta di questo turno
    called: list[str] = field(default_factory=list)  # nomi degli strumenti chiamati
    reads: list[tuple[str, dict]] = field(default_factory=list)  # letture dai moduli, per il diario


def clean(o):
    """Toglie lo spazio invisibile che l'adattatore di Claude mette dopo "@" (non deve finire in nessun modulo)."""
    if isinstance(o, str):
        return o.replace("​", "")
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [clean(x) for x in o]
    return o


def build_tools(deps: AgentDeps, proposals: Proposals) -> list[ToolSpec]:
    def registra(a):
        out = {"errori": []}
        for m in deps.modules:
            if a.get(m.write_field):
                items, errors = m.prepare(clean(a[m.write_field]))
                proposals.by_module[m.key] = Proposal(items or None, errors)
                out[m.write_field], out["errori"] = len(items), out["errori"] + errors
        if len(out) == 1:
            out["errori"].append("niente da registrare")
        return out

    def imposta_fuso(a):
        deps.state.set_tz(a["fuso"])
        return {"fuso": a["fuso"], "oggi": deps.state.today(deps.now()).isoformat()}

    def spec(name, description, schema, fn, final=False, read=False) -> ToolSpec:
        async def handler(args: dict) -> dict:
            proposals.called.append(name)
            if read:
                proposals.reads.append((name, clean(args or {})))
            try:  # le chiamate sotto sono bloccanti (HTTP, Sheets): fuori dal loop
                return await asyncio.to_thread(fn, args or {})
            except Exception as e:  # mai sollevare verso il modello: l'errore torna come risultato
                return {"errore": f"{name} non riuscito: {e}"}
        return ToolSpec(name, description, schema, handler, final)

    reads = [spec(t.name, t.description, t.schema, t.fn, read=True) for m in deps.modules for t in m.tools()]
    fields = {m.write_field: {"type": "array", "items": m.write_schema} for m in deps.modules}
    return [
        *reads,
        spec("registra", "Salva subito le voci di tutti gli ambiti. Una sola chiamata con tutto quello che c'è nel "
             "messaggio. Per i conteggi indica sempre il valore finale.", obj(fields, required=[]), registra, final=True),
        spec("imposta_fuso", "Imposta subito il fuso orario corrente (IANA, es. Asia/Bangkok).",
             obj({"fuso": {"type": "string"}}), imposta_fuso),
    ]
