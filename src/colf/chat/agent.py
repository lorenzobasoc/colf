"""Agente della chat: prompt, strumenti, sessione e timeout. Neutro rispetto al fornitore."""
import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path

from colf.chat.providers.base import AgentProvider, ProviderError
from colf.chat.modules.base import Proposal
from colf.chat.tools import AgentDeps, Proposals, Write, build_tools

log = logging.getLogger(__name__)
PROMPT = (Path(__file__).with_name("prompt.md")).read_text(encoding="utf-8")
WEEKDAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]


@dataclass
class Turn:
    text: str
    proposals: dict[str, Proposal] = field(default_factory=dict)  # chiave del modulo -> voci da scrivere
    tools: list[str] = field(default_factory=list)
    reads: list[tuple[str, dict]] = field(default_factory=list)
    session: str | None = None  # id della sessione del fornitore, per poterla cancellare


class AgentError(Exception):
    def __init__(self, user_message: str):
        super().__init__(user_message)
        self.user_message = user_message


class Agent:
    def __init__(self, provider: AgentProvider, deps: AgentDeps, timeout_s: float):
        self.provider, self.deps, self.timeout_s = provider, deps, timeout_s

    def system_prompt(self) -> str:
        tz = self.deps.state.tz
        local = self.deps.now().astimezone(tz)
        return (f"{PROMPT}\nOggi è {WEEKDAYS[local.weekday()]} {local.date().isoformat()}, ore {local:%H:%M}, "
                f"fuso {tz.key}.\n" + "".join(m.prompt for m in self.deps.modules))

    async def _context(self, message: str) -> str:
        parts = []
        for m in self.deps.modules:
            try:
                parts.append(await asyncio.to_thread(m.context, message))
            except Exception:  # modulo giù: l'agente legge con gli strumenti e riporta l'errore
                log.warning("contesto del modulo %s non disponibile", m.key, exc_info=True)
        return "".join(p + "\n" for p in parts if p)

    async def run(self, message: str, images: list[bytes] | None = None, write: Write | None = None) -> Turn:
        state, name = self.deps.state, self.provider.name
        proposals = Proposals()
        tools = build_tools(self.deps, proposals, write)
        # Una sessione nata con altri strumenti non si riprende: il modello richiamerebbe quelli che non ci sono più.
        key = f"{name}:{','.join(sorted(t.name for t in tools))}"
        try:
            async with asyncio.timeout(self.timeout_s):
                system = self.system_prompt() + await self._context(message)
                result = await self.provider.run(message, system, tools, state.session_for(key), images=images)
        except TimeoutError:
            raise AgentError(f"Nessuna risposta in tempo ({self.timeout_s:g} s): riprova tra poco.") from None
        except ProviderError as e:
            raise AgentError(e.user_message) from e
        finally:  # una scrittura partita non si interrompe: deve arrivare alla sua scheda con il Rollback
            await asyncio.gather(*proposals.writes, return_exceptions=True)
        if result.session:
            state.set_session(key, result.session)  # sovrascrive anche la sessione di un altro fornitore
        return Turn(result.text, proposals.by_module, proposals.called, proposals.reads, result.session)
