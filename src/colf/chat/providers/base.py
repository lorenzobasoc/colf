"""Contratti neutri rispetto al fornitore: strumenti in JSON Schema, sessione opaca."""
from dataclasses import dataclass
from typing import Awaitable, Callable, Protocol


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: dict  # JSON Schema
    handler: Callable[[dict], Awaitable[dict]]  # non solleva: gli errori tornano come {"errore": "..."}
    final: bool = False  # se riesce senza errori il turno finisce lì, senza una risposta del modello; "continua" nel risultato lo evita


@dataclass(frozen=True)
class AgentResult:
    text: str
    session: str | None


class ProviderError(Exception):
    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


class AgentProvider(Protocol):
    name: str

    async def run(self, message: str, system_prompt: str, tools: list[ToolSpec], session: str | None,
                  images: list[bytes] | None = None) -> AgentResult: ...  # images: JPEG, uno per foto

    async def ask(self, instructions: str, text: str, schema: dict) -> dict: ...  # ProviderError se non risponde

    def delete_session(self, session_id: str) -> None: ...  # non solleva


class RouterProvider(Protocol):
    """Fase 2: router di decisione. Nessuna implementazione per ora."""

    async def decide(self, state: str, questions: dict) -> dict: ...
