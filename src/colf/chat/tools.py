"""Strumenti dell'agente, neutri rispetto al fornitore. `registra` scrive subito con la funzione `write` ricevuta dal bot; le voci che chiudono il turno (`closes`) le salva il bot a fine turno.

Gli strumenti di lettura vengono dai moduli (`colf.chat.modules`); qui ci sono solo `registra` e `imposta_fuso`."""
import asyncio
import inspect
from dataclasses import dataclass, field
from datetime import datetime
from typing import Awaitable, Callable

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
    writes: set[asyncio.Task] = field(default_factory=set)  # scritture in corso: l'agente le aspetta anche se il turno salta


Write = Callable[[Module, Proposal], Awaitable[str]]  # scrive, avvisa l'utente e torna il riepilogo per il modello


def clean(o):
    """Toglie lo spazio invisibile che l'adattatore di Claude mette dopo "@" (non deve finire in nessun modulo)."""
    if isinstance(o, str):
        return o.replace("​", "")
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [clean(x) for x in o]
    return o


def build_tools(deps: AgentDeps, proposals: Proposals, write: Write | None = None) -> list[ToolSpec]:
    async def registra(a):
        out, done, closing = {"errori": []}, [], False
        for m in deps.modules:
            if a.get(m.write_field):
                items, errors = await asyncio.to_thread(m.prepare, clean(a[m.write_field]))
                out[m.write_field], out["errori"] = len(items), out["errori"] + errors
                proposal = Proposal(items or None, errors)
                closes = write is None or bool(items) and getattr(m, "closes", lambda _: False)(items)
                if closes:
                    proposals.by_module[m.key] = proposal
                    closing = True
                elif items:
                    task = asyncio.ensure_future(write(m, proposal))
                    proposals.writes.add(task)
                    done.append(await asyncio.shield(task))
        if len(out) == 1:
            out["errori"].append("niente da registrare")
        if done:
            out["esito"] = done
        if write and not closing:
            out["continua"] = True
        return out

    def imposta_fuso(a):
        deps.state.set_tz(a["fuso"])
        return {"fuso": a["fuso"], "oggi": deps.state.today(deps.now()).isoformat()}

    def spec(name, description, schema, fn, final=False, read=False) -> ToolSpec:
        async def handler(args: dict) -> dict:
            proposals.called.append(name)
            if read:
                proposals.reads.append((name, clean(args or {})))
            try:  # le funzioni non async sono bloccanti (HTTP, Sheets): fuori dal loop
                if inspect.iscoroutinefunction(fn):
                    return await fn(args or {})
                return await asyncio.to_thread(fn, args or {})
            except Exception as e:  # mai sollevare verso il modello: l'errore torna come risultato
                return {"errore": f"{name} non riuscito: {e}"}
        return ToolSpec(name, description, schema, handler, final)

    reads = [spec(t.name, t.description, t.schema, t.fn, read=True) for m in deps.modules for t in m.tools()]
    fields = {m.write_field: {"type": "array", "items": m.write_schema} for m in deps.modules}
    return [
        *reads,
        spec("registra", "Salva subito le voci di tutti gli ambiti e ne restituisce l'esito. Metti in una chiamata tutto "
             "quello che sai già di dover scrivere. Per i conteggi indica sempre il valore finale.", obj(fields, required=[]), registra, final=True),
        spec("imposta_fuso", "Imposta subito il fuso orario corrente (IANA, es. Asia/Bangkok).",
             obj({"fuso": {"type": "string"}}), imposta_fuso),
    ]
