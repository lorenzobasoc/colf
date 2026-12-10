"""Avvio del bot della chat: `python -m colf.chat`. L'ambiente si legge solo in main()."""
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


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)  # le URL contengono il token del bot
    from dotenv import load_dotenv
    load_dotenv()

    from colf.chat import chat_log, config
    from colf.chat.agent import Agent
    from colf.chat.bot import ChatBot, build_application
    from colf.chat.expenses import ExpensesClient
    from colf.chat.pillars import PillarsClient, apply
    from colf.chat.state import ChatState
    from colf.chat.tools import AgentDeps

    env = os.environ
    expenses = ExpensesClient.from_env(env["EXPENSES_URL"], env["EXPENSES_TOKEN"])
    shared_with = shared_name(expenses)  # serve alle schede: va letto all'avvio

    def now() -> datetime:
        return datetime.now(timezone.utc)

    state_path = Path(env.get("CHAT_STATE_PATH", "data/chat-state.json")).expanduser()
    log_path = Path(env.get("CHAT_LOG_PATH", "data/chat-log.jsonl")).expanduser()
    for p in (state_path, log_path):
        p.parent.mkdir(parents=True, exist_ok=True)
    state = ChatState(state_path, env.get("CHAT_DEFAULT_TZ", "UTC"))
    pillars = PillarsClient.from_env(env["PILLARS_URL"], env["PILLARS_TOKEN"])
    cfg = config.load()  # CHAT_CONFIG_PATH; CLAUDE_BIN lo legge il fornitore
    agent = Agent(config.build_agent_provider(cfg), AgentDeps(expenses, pillars, state, now),
                  float(cfg.agent.get("timeout_s", 120)))
    chat_log.prune(log_path, now())
    bot = ChatBot(agent,
                  expenses.commit,
                  expenses.remove,
                  lambda entries: apply(entries, pillars, state.today(now())),
                  state, int(env["TELEGRAM_CHAT_ID"]), shared_with, log_path, now)
    build_application(env["TELEGRAM_BOT_TOKEN"], bot).run_polling()


if __name__ == "__main__":
    main()
