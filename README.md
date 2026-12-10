# colf

Colf is my personal assistant, controlled via Telegram. It is an agent powered by
**Claude**, through a Claude Code subscription login (no API key). I write to it in
plain language, with text or photos, and it writes into my own services: expenses
and the health diary are not stored by Colf.

It talks over HTTP to two separate modules, each with its own token:

- [money-ledger](https://github.com/lorenzobasoc/money-ledger) for **expenses**;
- **health-pillars** (Pillars) for my **health diary**: sleep, mood, exercise, meals,
  drinks and activities.

## What it does

- **Expenses**: I send a message such as `"coffee 3.50 yesterday"` or `"dinner 42,
  split in half"`. Colf proposes the expense (date, category, amount, shared or not)
  and saves it right away. Any currency is converted to EUR by money-ledger.
- **Rollback**: every save shows a card with a **Rollback** button for two minutes.
- **Health diary**: `"slept badly"` logs sleep, `"30 min run, 5 km"` logs an activity.
  Colf reads the current day first, so `"two more beers"` adds to the drink count and
  `"three in total"` sets it.
- **Meal photos**: a photo of a dish gets an estimate of protein, vegetable portions
  and protein sources, and is saved as a meal without asking. A caption takes
  precedence over the estimate.
- **Receipts**: a photo of a receipt is saved as an expense.
- **Questions**: `"how much did I spend this month?"` or `"what did I log on
  Tuesday?"` read the data from the services.
- **Corrections**: the bot cannot edit or delete a saved expense. I use Rollback or
  fix it by hand in money-ledger.

Colf answers in Italian, and only in my own Telegram chat.

## How it works

- `python -m colf.chat` runs the Telegram bot. Each message goes to Claude, which
  calls tools to read and write the two services.
- Claude runs through the local `claude` CLI on the subscription login. The bot
  refuses to run if an API key or a similar variable is set in its environment.
- The model and its effort are set in `config/chat.toml`.
- The bot keeps the chat session state and a local log of its actions, in files set
  by `CHAT_STATE_PATH` and `CHAT_LOG_PATH`.
- If the expense service is down at start, the bot still starts. Expense requests
  report an error until the service is back.

## Layout

```
config/chat.toml        provider settings for the chat agent
deploy/                 systemd unit and environment example for the chat bot
docs/chat-setup.md      how to install and run the chat bot
src/colf/chat/          chat bot, agent, providers, Pillars and expense clients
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
