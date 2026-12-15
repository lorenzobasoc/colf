"""Avvio del bot della chat: `python -m colf.chat`. L'ambiente si legge solo in main()."""
import asyncio
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)
FALLBACK_SHARED_WITH = "Condivisa"  # nome per le schede se il servizio spese non risponde all'avvio


def shared_name(expenses) -> str:
    """Nome di chi divide le spese, dal servizio spese. Se non risponde, il bot parte lo stesso."""
    try:
        return expenses.categories()["shared_with"]
    except Exception:
        log.warning("servizio spese non raggiungibile all'avvio: uso %r nelle schede", FALLBACK_SHARED_WITH,
                    exc_info=True)
        return FALLBACK_SHARED_WITH


def open_memory(path: Path, now, tz, forget_session=lambda s: None):
    """La memoria, o None se il file non si apre: il bot parte lo stesso."""
    from paper_trail import Memory
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        memory = Memory(path, now, tz)
        for session_id in memory.recover():
            forget_session(session_id)
        return memory
    except Exception:
        log.exception("memoria non disponibile: il bot parte senza")
        return None


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # le URL contengono il token del bot
    from dotenv import load_dotenv
    load_dotenv()

    from colf.chat import config
    from colf.chat.agent import Agent
    from colf.chat.bot import ChatBot, build_application
    from colf.chat.expenses import ExpensesClient
    from colf.chat.modules.expenses import ExpensesModule
    from colf.chat.modules.memory import MemoryModule
    from colf.chat.modules.pillars import PillarsModule
    from colf.chat.pillars import PillarsClient
    from colf.chat.state import ChatState
    from colf.chat.tools import AgentDeps

    env = os.environ
    expenses = ExpensesClient.from_env(env["EXPENSES_URL"], env["EXPENSES_TOKEN"])
    shared_with = shared_name(expenses)  # serve alle schede: va letto all'avvio

    def now() -> datetime:
        return datetime.now(timezone.utc)

    state_path = Path(env.get("CHAT_STATE_PATH", "data/chat-state.json")).expanduser()
    memory_path = Path(env.get("MEMORY_DB_PATH", "data/memory.sqlite")).expanduser()
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state = ChatState(state_path, env.get("CHAT_DEFAULT_TZ", "UTC"))

    def today():
        return state.today(now())

    # Un modulo per ambito: per aggiungerne uno basta implementare `Module` e metterlo qui.
    modules = [ExpensesModule(expenses, today, shared_with),
               PillarsModule(PillarsClient.from_env(env["PILLARS_URL"], env["PILLARS_TOKEN"]), today)]
    if env.get("NOTION_TOKEN"):  # senza token il bot parte senza note
        from colf.chat.modules.notes import NotesModule
        from colf.chat.notes import NotionNotes
        modules.append(NotesModule(NotionNotes.from_env(env["NOTION_TOKEN"])))
    cfg = config.load()  # CHAT_CONFIG_PATH; CLAUDE_BIN lo legge il fornitore
    provider = config.build_agent_provider(cfg)
    timeout_s = float(cfg.agent.get("timeout_s", 120))
    memory = open_memory(memory_path, now, lambda: state.tz, provider.delete_session)
    if memory:
        modules.append(MemoryModule(memory, lambda: not state.has_session(), provider.delete_session, state.reset))

    async def ask(instructions: str, text: str, schema: dict) -> dict:
        async with asyncio.timeout(2 * timeout_s):  # nessuno aspetta, ma una CLI bloccata non deve restare lì
            return await provider.ask(instructions, text, schema)

    agent = Agent(provider, AgentDeps(modules, state, now), timeout_s)
    bot = ChatBot(agent, modules, state, int(env["TELEGRAM_CHAT_ID"]), memory, ask, provider.delete_session, now)
    build_application(env["TELEGRAM_BOT_TOKEN"], bot).run_polling()


if __name__ == "__main__":
    main()
