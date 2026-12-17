"""Contratto di un modulo della chat: un ambito (spese, Pillars, un domani Notion…) che l'agente sa leggere e scrivere.

Un modulo può parlare HTTP con un altro servizio o stare tutto dentro questo progetto: alla chat non interessa.
Per aggiungerne uno basta implementare `Module` e metterlo nella lista di `__main__.py`."""
from dataclasses import dataclass
from typing import Callable, Protocol

Result = tuple[str, bool, str]  # (etichetta, riuscita, messaggio)
DATE = {"type": "string", "description": "data ISO AAAA-MM-GG"}


def obj(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required if required is not None else list(props)}


@dataclass(frozen=True)
class Tool:
    """Strumento di lettura: `fn` è bloccante (HTTP, Sheets) e restituisce un dict; gli errori li gestisce la chat."""
    name: str
    description: str
    schema: dict
    fn: Callable[[dict], dict]


@dataclass
class Proposal:
    items: list | None  # voci pronte da scrivere; None se nessuna è valida
    errors: list[str]


class Module(Protocol):
    key: str  # breve e stabile: finisce nel registro dei messaggi e nei bottoni di Telegram
    prompt: str  # istruzioni per il modello su questo ambito
    write_field: str  # nome del campo di `registra` che contiene le voci di questo modulo
    write_schema: dict  # JSON Schema di una voce
    diary: bool  # False: le sue scritture non vanno nel diario della memoria

    def tools(self) -> list[Tool]: ...

    def context(self, message: str) -> str:
        """Dati da mettere nel prompt a ogni turno (stringa vuota se non servono)."""

    def prepare(self, raw: list[dict]) -> tuple[list, list[str]]:
        """Valida le voci proposte dal modello -> (voci pronte, errori). Non scrive."""

    # Facoltativo: `closes(items) -> bool`, vero se queste voci si scrivono a fine turno e senza risposta del modello.

    def write(self, items: list) -> list[Result]: ...

    def card(self, items: list, results: list[Result], errors: list[str]) -> str:
        """Riepilogo da mandare dopo la scrittura."""

    def undo_items(self, items: list) -> list:
        """Cosa serve per annullare la scrittura appena fatta (lista vuota: non annullabile)."""

    def rollback(self, undo: list) -> list[Result]: ...

    def expired(self, undo: list) -> None:
        """Il rollback non è più possibile."""

    def hint(self, error: Exception) -> str:
        """Cosa dire all'utente dopo un errore di scrittura o rollback."""

    def retryable(self, error: Exception) -> bool:
        """Dopo questo errore di rollback non è cambiato nulla e il bottone si può riusare."""
