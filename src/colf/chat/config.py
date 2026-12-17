"""Configurazione dei fornitori della chat da `config/chat.toml` (percorso in CHAT_CONFIG_PATH)."""
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path

from colf.chat import providers
from colf.chat.providers.base import AgentProvider


@dataclass(frozen=True)
class ChatConfig:
    agent: dict
    router: dict


def load(path: Path | None = None) -> ChatConfig:
    path = Path(path or os.environ.get("CHAT_CONFIG_PATH", "config/chat.toml"))
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    agent = dict(data.get("agent", {}))
    profiles = {k: agent.pop(k) for k, v in list(agent.items()) if isinstance(v, dict)}
    if use := agent.pop("use", None):
        if use not in profiles:
            raise ValueError(f"profilo dell'agente sconosciuto {use!r}; disponibili: {', '.join(profiles)}")
        agent |= profiles[use]
    cfg = ChatConfig(agent=agent, router=dict(data.get("router", {"provider": "none"})))
    if cfg.router.get("provider") not in providers.ROUTERS:
        raise ValueError(f"router sconosciuto {cfg.router.get('provider')!r}; disponibili: {', '.join(providers.ROUTERS)}")
    return cfg


def build_agent_provider(cfg: ChatConfig) -> AgentProvider:
    name = cfg.agent.get("provider")
    if name not in providers.AGENTS:
        raise ValueError(f"fornitore dell'agente sconosciuto {name!r}; disponibili: {', '.join(providers.AGENTS)}")
    provider = providers.AGENTS[name](cfg.agent)
    own = provider.delete_session

    def delete_session(session_id: str) -> None:
        # Dopo un cambio di fornitore "dimentica" deve cancellare anche le sessioni nate con quello di prima.
        own(session_id)
        for backend in (providers.claude_sdk, providers.api):
            backend.delete_session(session_id)

    provider.delete_session = delete_session
    return provider
