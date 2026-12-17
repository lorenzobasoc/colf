# colf

Colf is my personal assistant, controlled via Telegram. It is an agent powered by
a cloud LLM. I write to it in
plain language, with text or photos, and it writes into my own services: expenses
and the health diary.

Each area it handles is a module behind one common interface: each of my services
is a module, and so is its memory. Today there are four:

- **expenses**, through [money-ledger](https://github.com/lorenzobasoc/money-ledger);
- **health diary** (sleep, mood, exercise, meals and activities), through
  [health-pillars](https://github.com/lorenzobasoc/health-pillars) (Pillars);
- **notes** (Notion for now, behind a small interface): reads and edits the pages shared with the integration;
- **memory** of past conversations, decisions and habits, through
  [paper-trail](https://github.com/lorenzobasoc/paper-trail), a library of mine that
  runs inside the bot.

## What it does

- **Chat**: I talk to it in plain language, with text or photos, and it figures out
  what to do.
- **Expenses**: it records what I spend and answers questions about it.
- **Health diary**: it logs how my days go, from sleep to meals and exercise.
- **Memory**: it remembers past conversations, decisions and habits, forgets on
  request, and `/ricordi` shows what it knows.
- **Rollback**: anything it saves can be undone with one tap.

Colf is only the agent that connects the modules: each one owns its data and logic.

## How it works

- `python -m colf.chat` runs the Telegram bot. Each message goes to Claude, which
  calls the tools of the modules to read and write.
- Claude runs through the local `claude` CLI on the subscription login. The bot
  refuses to run if an API key or a similar variable is set in its environment.
- How the model is called is set in `config/chat.toml`: `use` picks a profile, either
  the Claude CLI or any OpenAI-compatible HTTP API. Switching is that line and a restart.
- The memory is a separate library,
  [paper-trail](https://github.com/lorenzobasoc/paper-trail): one SQLite file
  (`MEMORY_DB_PATH`) with a diary, session and month summaries and memories. When a
  conversation is over, Claude summarises it in the background; a new message
  interrupts that. If the file cannot be opened the bot runs without memory.
- The time zone and the current Claude session are kept in `CHAT_STATE_PATH`.
- If the expense service is down at start, the bot still starts. Expense requests
  report an error until the service is back.

## Modules

A module implements `Module` (`src/colf/chat/modules/base.py`). It provides:

- its read tools and its instructions for the model;
- how to validate and write what the model proposes;
- the summary card sent after a write, and how to roll it back.

A module can call an external service or live entirely inside this project. To add
one, implement the interface and add it to the list in `src/colf/chat/__main__.py`.

## Layout

```
config/chat.toml        provider settings for the chat agent
deploy/                 systemd unit and environment example for the chat bot
docs/chat-setup.md      how to install and run the chat bot
src/colf/chat/          chat bot, agent, providers, Pillars and expense clients
src/colf/chat/modules/  the module interface and one file per module
src/colf/http.py        small JSON client with bounded retries
src/tests/              pytest suite (no network)
```

## Development

```bash
uv sync
uv run pytest
```

Tests do not touch the network: the expense and Pillars services, and the Claude
CLI, are replaced by fakes in the test modules.

## Configuration

Settings come from the environment (see `deploy/chat.env.example`). Secrets never
go in the repository.

See [docs/chat-setup.md](docs/chat-setup.md) for the deployment steps.

---

More features will come over time.
