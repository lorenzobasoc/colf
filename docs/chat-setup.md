# Chat Telegram: installazione

Il bot `python -m colf.chat` gira come servizio systemd su un server Linux, con
Python >= 3.13. Lo stesso host ospita il servizio spese e il servizio Pillars, a cui
il bot parla solo via loopback (`127.0.0.1`).

Nei comandi sotto, `<host>` è il server, `colf` l'utente di servizio, `/opt/colf` la
cartella del codice, `/var/lib/colf` lo stato e `/etc/colf` la configurazione.
Sostituire con i propri valori.

## Prima di iniziare

- Il servizio spese (money-ledger) è installato su `EXPENSES_URL`. Il bot lo legge
  all'avvio per il nome di chi divide le spese, ma parte anche se non risponde.
- Il servizio Pillars è installato, con un token di servizio per il bot.
- Il token del bot Telegram è stato creato con BotFather, e si conosce il proprio
  chat ID. Un solo bot per token: se un altro processo fa polling con lo stesso
  token, Telegram risponde `Conflict: terminated by other getUpdates request`.
- Claude Code è installato sul server e fatto il login con l'abbonamento claude.ai
  (vedi sotto).

## 1. Copiare il codice

Dalla radice del repo, sul proprio computer:

```sh
COPYFILE_DISABLE=1 tar czf /tmp/colf.tgz --exclude=__pycache__ src config deploy pyproject.toml uv.lock
scp /tmp/colf.tgz <host>:/tmp/
ssh -t <host> 'sudo mkdir -p /opt/colf && sudo tar xzf /tmp/colf.tgz --no-same-owner -C /opt/colf && rm /tmp/colf.tgz'
rm /tmp/colf.tgz
```

`config/chat.toml` è obbligatorio.

## 2. Dipendenze

Serve `uv` installato sul server (per tutti gli utenti, in un percorso che `root`
vede). Nella cartella del codice, con il lock `uv.lock`. `UV_PYTHON_DOWNLOADS=never`
impedisce a uv di scaricare un Python: usa quello di sistema, >= 3.13.
Serve anche `git`: la memoria (`paper-trail`) si installa dal suo repo pubblico, alla
versione fissata in `pyproject.toml`.

```sh
ssh -t <host> 'cd /opt/colf && sudo env UV_PYTHON_DOWNLOADS=never uv sync --frozen --no-dev'
```

Se `uv` non è nel PATH di `root` (`env: 'uv': No such file or directory`), nel comando va
il suo percorso completo.

Il servizio usa `/opt/colf/.venv/bin/python`.

Il bot parte anche se il servizio spese è giù: in quel caso le schede usano il nome
`Condivisa` e le spese danno errore finché il servizio non torna.

## 3. Configurazione

Copiare l'esempio e riempirlo con i valori veri. Se `chat.env` esiste già non viene
sovrascritto, viene solo aperto:

```sh
ssh -t <host> '(sudo test -e /etc/colf/chat.env || sudo install -m 640 -o root -g colf /opt/colf/deploy/chat.env.example /etc/colf/chat.env) && sudo nano /etc/colf/chat.env'
```

Variabili richieste: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `EXPENSES_URL`,
`EXPENSES_TOKEN`, `PILLARS_URL`, `PILLARS_TOKEN`. Opzionali: `CLAUDE_BIN` (percorso
della CLI `claude` dell'utente `colf`), `CHAT_DEFAULT_TZ` (fuso iniziale, es.
`UTC`), `CHAT_CONFIG_PATH`, `NOTION_TOKEN` (note su Notion: lo stesso token dell'integrazione già usata da money-ledger, in
`/etc/colf/money-ledger.env`; Colf vede le pagine condivise con quell'integrazione; senza, il modulo note non parte).

Il token del servizio spese (`EXPENSES_TOKEN`) deve essere uguale a quello
configurato sul servizio spese. Lo stesso vale per Pillars.

Non impostare `ANTHROPIC_API_KEY` o variabili simili: il profilo `claude` rifiuta le
configurazioni con chiave API e usa solo il login claude.ai.

## 4. Login di Claude

Come utente `colf`:

```sh
ssh -t <host> 'sudo -iu colf claude auth login'
ssh -t <host> 'sudo -iu colf claude auth status'
```

In `auth status`, `authMethod` deve essere `claude.ai`. Il bot controlla il login a
ogni messaggio, quindi non serve riavviarlo dopo un nuovo login.

## 5. Avvio

```sh
ssh -t <host> 'sudo cp /opt/colf/deploy/colf-chat.service /etc/systemd/system/ && sudo systemd-analyze verify /etc/systemd/system/colf-chat.service && sudo systemctl daemon-reload && sudo systemctl enable --now colf-chat'
ssh -t <host> 'systemctl status colf-chat; sudo journalctl -u colf-chat -n 50 --no-pager'
```

Log in diretta: `sudo journalctl -u colf-chat -f`. Dopo un aggiornamento del codice o di
`chat.env`: `sudo systemctl restart colf-chat`.

## Controlli al primo avvio

Dal telefono, con il journal aperto:

1. **Strumenti.** Chiedere quanto si è speso nel mese. La risposta deve riportare i
   totali del servizio spese. Una risposta generica significa che l'agente non
   chiama gli strumenti.
2. **Ripresa della sessione.** Subito dopo, chiedere "e il mese scorso?". Deve capire
   che si parla ancora di spese. Se dà errore, controllare che
   `/var/lib/colf/.claude` sia scrivibile da `colf`. `/nuova` azzera il contesto.
3. **Memoria.** Il servizio è limitato a 400 MB (`MemoryMax`). Durante e dopo una
   richiesta:

   ```sh
   systemctl show colf-chat -p MemoryCurrent -p MemoryPeak -p NRestarts
   sudo journalctl -k | grep -i oom
   ```

4. **Scrittura e rollback.** Una spesa e una modifica Pillars di prova: controllare
   che compaiano nel servizio spese e in Pillars. Poi il tasto Rollback su entrambe:
   le voci devono sparire, e dopo 2 minuti il tasto scompare.

## Cambiare LLM

`use` in `config/chat.toml` sceglie uno dei profili `[agent.*]` dello stesso file:

- `provider = "claude-agent-sdk"`: la CLI `claude`, sull'abbonamento (default).
- `provider = "api"`: qualsiasi API in formato OpenAI chat completions, con tool calling
  (e immagini, per le foto). Campi: `base_url`, `model`, `api_key_env` (nome della variabile
  con la key; da omettere se l'endpoint non la vuole, es. Ollama).

Per passare per esempio a OpenRouter:

1. aggiungere `OPENROUTER_API_KEY=...` a `/etc/colf/chat.env`;
2. mettere `use = "openrouter"` in `config/chat.toml` (nel repo e poi deploy: una modifica
   fatta solo in `/opt/colf` viene sovrascritta dal deploy successivo);
3. `sudo systemctl restart colf-chat`, poi rifare i "Controlli al primo avvio" e provare una foto.

Per tornare indietro, `use = "claude"` e riavvio. Il login di Claude serve solo al profilo `claude`.
La conversazione in corso non passa da un fornitore all'altro; la memoria sì. Le sessioni
del profilo `api` stanno in `chat-sessions/` accanto a `CHAT_STATE_PATH`.

## Se si perde il login di Claude

Il bot risponde con un errore su login e limiti. Rifare il login come sopra (punto 4).

## Fermare

```sh
ssh -t <host> 'sudo systemctl disable --now colf-chat'
```

## La memoria

Sta in `/var/lib/colf/memory.sqlite` (permessi 600), con una copia al giorno in
`memory.sqlite.bak` sullo stesso disco: protegge da un file rovinato, non dalla perdita del
server. Il comando `/ricordi` del bot mostra cosa c'è dentro.

Le versioni precedenti tenevano un registro in `/var/lib/colf/chat-log.jsonl`, che non si usa
più: dopo l'aggiornamento eliminarlo a mano.

```sh
ssh -t <host> 'sudo rm -f /var/lib/colf/chat-log.jsonl'
```
