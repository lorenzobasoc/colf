"""Bot Telegram della chat: un agente alla volta, scrittura immediata, riepilogo con rollback per 2 minuti.

Neutro rispetto al fornitore: nessun import di SDK LLM qui."""
import asyncio
import contextlib
import dataclasses
import logging
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from telegram.constants import ChatAction
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from colf.chat import cards, chat_log
from colf.chat.agent import AgentError
from colf.chat.state import ChatState

log = logging.getLogger(__name__)
BUSY = "⏳ Sto ancora rispondendo…"
TAKEN = "👀 Ricevuto, ci penso…"
TAKEN_PHOTO = "📷 Foto ricevuta, la guardo…"
STALE = "Non si può più annullare."
GONE = "⚠️ ROLLBACK NON FATTO: tempo scaduto o bot riavviato. La modifica è ancora salvata."
UNDONE = "↩️ ROLLBACK FATTO: modifica annullata."
RUNNING = "⏳ Rollback in corso…"
UNDO_SECONDS = 120


def _clean(o):
    """Toglie lo spazio invisibile che l'adattatore di Claude mette dopo "@" (non deve finire sul foglio)."""
    if isinstance(o, str):
        return o.replace("​", "")
    if isinstance(o, dict):
        return {k: _clean(v) for k, v in o.items()}
    if isinstance(o, list):
        return [_clean(x) for x in o]
    return o


class ChatBot:
    def __init__(self, agent, commit_expenses: Callable[[list[dict]], None],
                 remove_expenses: Callable[[list[dict]], None],
                 apply_pillars: Callable[[list[dict]], list[tuple[str, bool, str]]], state: ChatState, chat_id: int,
                 shared_with: str, log_path: Path, now: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
                 undo_seconds: float = UNDO_SECONDS):
        self.agent, self.commit_expenses, self.remove_expenses = agent, commit_expenses, remove_expenses
        self.apply_pillars, self.undo_seconds = apply_pillars, undo_seconds
        self.state, self.chat_id, self.log_path, self.now = state, chat_id, log_path, now
        self.shared_with = shared_with  # nome di chi divide le spese (dal servizio spese)
        self.lock = asyncio.Lock()  # una richiesta all'agente alla volta
        self.undo: dict[str, dict] = {}  # token -> scrittura annullabile; si perde al riavvio
        self.running: set[str] = set()  # token dei rollback in corso
        self.timers: set[asyncio.Task] = set()  # riferimenti, altrimenti il GC può fermare i task

    def _mine(self, update) -> bool:
        return update.effective_chat is not None and update.effective_chat.id == self.chat_id

    def _log(self, text, tools, proposals, outcome) -> None:
        try:
            chat_log.append(self.log_path, {"ts": self.now().isoformat(), "text": text, "tools": tools,
                                            "proposals": proposals, "outcome": outcome})
        except OSError:
            log.exception("registro dei messaggi non scritto")

    async def _send(self, context, text: str, reply_markup=None):
        return await context.bot.send_message(chat_id=self.chat_id, text=text, reply_markup=reply_markup)

    async def _edit(self, context, message_id: int, text: str | None, reply_markup=None) -> None:
        """Aggiorna una scheda (di default senza bottoni); una modifica fallita (messaggio vecchio) non blocca nulla."""
        try:
            if text is None:
                await context.bot.edit_message_reply_markup(chat_id=self.chat_id, message_id=message_id,
                                                            reply_markup=reply_markup)
            else:
                await context.bot.edit_message_text(text, chat_id=self.chat_id, message_id=message_id,
                                                    reply_markup=reply_markup)
        except Exception:
            log.warning("scheda %s non aggiornata", message_id, exc_info=True)

    async def _typing(self, context) -> None:
        while True:
            with contextlib.suppress(Exception):
                await context.bot.send_chat_action(chat_id=self.chat_id, action=ChatAction.TYPING)
            await asyncio.sleep(4)  # l'azione di Telegram dura ~5 s

    async def on_message(self, update, context) -> None:
        if not self._mine(update):
            return
        photos = getattr(update.message, "photo", None)
        caption = (update.message.caption or "") if photos else ""
        text = f"[foto] {caption}".strip() if photos else update.message.text
        if self.lock.locked():
            await self._send(context, BUSY)
            return
        async with self.lock:
            self.state.touch(self.now())
            await self._send(context, TAKEN_PHOTO if photos else TAKEN)
            typing = asyncio.create_task(self._typing(context))
            try:
                image = None
                if photos:  # l'ultima è la più grande (Telegram la comprime a JPEG, max 1280 px)
                    file = await photos[-1].get_file()
                    image = bytes(await file.download_as_bytearray())
                turn = await self.agent.run(text, image)
            except Exception as e:
                if not isinstance(e, AgentError):
                    log.exception("errore imprevisto dell'agente")
                self.state.reset()  # una sessione da riprendere rotta fallirebbe per sempre
                self._log(text, [], [], "error")
                await self._send(context, "⚠️ " + (e.user_message if isinstance(e, AgentError) else "Errore imprevisto: riprova."))
                return
            finally:
                typing.cancel()
            kinds = [k for k, v in (("exp", turn.expenses), ("pil", turn.pillars)) if v is not None]
            self._log(text, turn.tools, kinds, None)
            for i in range(0, len(turn.text), cards.LIMIT):
                await self._send(context, turn.text[i:i + cards.LIMIT])
            meta = {"text": text, "tools": turn.tools}
            await self._write(context, "exp", turn.expenses, turn.expense_errors, meta)
            await self._write(context, "pil", turn.pillars, turn.pillars_errors, meta)

    async def _write(self, context, kind: str, items: list[dict] | None, errors: list[str], meta: dict) -> None:
        """Scrive subito e manda il riepilogo, con il rollback se qualcosa è stato scritto."""
        errors = _clean(errors)
        if items is None:
            if errors:
                await self._send(context, "⚠️ " + "\n".join(errors))
            return
        if kind == "exp":
            items = _clean(items)
        else:
            items = [{**e, "change": dataclasses.replace(e["change"], data=_clean(e["change"].data)),
                      "label": _clean(e["label"])} for e in items]
        try:
            if kind == "exp":
                await asyncio.to_thread(self.commit_expenses, items)
                card = cards.fit(cards.expense_card(items, errors, self.shared_with), "\n\n✅ Scritte sul foglio.")
                undo = items
            else:
                results = await asyncio.to_thread(self.apply_pillars, items)
                today = self.state.today(self.now())
                days = ", ".join(cards.day_label(d, today) for d in sorted({e["change"].day for e in items}))
                card = cards.pillars_card(items, results, errors, days)
                undo = [e["undo"] for e in reversed(items) if "undo" in e]
        except Exception as e:
            log.warning("scrittura %s non riuscita: %s", kind, e)
            self._log(meta["text"], meta["tools"], [kind], "error")
            await self._send(context, f"⚠️ Scrittura non riuscita: {e}\n{self._hint(kind, items, e)}")
            return
        self._log(meta["text"], meta["tools"], [kind], "written")
        if not undo:
            await self._send(context, card)
            return
        token = secrets.token_urlsafe(8)
        sent = await self._send(context, card, cards.undo_keyboard(kind, token))
        self._offer_undo(context, token, {"kind": kind, "items": undo, "message_id": sent.message_id,
                                          "card": card, **meta})

    @staticmethod
    def _hint(kind: str, items: list[dict], error: Exception) -> str:
        # Solo il lock del sync garantisce che non sia cambiato nulla: altrimenti (es. timeout di rete dopo
        # che il servizio spese ha applicato la modifica, o più anni di cui uno già fatto) riprovare alla cieca è rischioso.
        if isinstance(error, TimeoutError) and kind == "exp":
            return "Riprova tra poco."
        return "Controlla il foglio prima di riprovare." if kind == "exp" else "Controlla l'app prima di riprovare."

    def _offer_undo(self, context, token: str, entry: dict) -> None:
        self.undo[token] = entry
        timer = asyncio.create_task(self._expire(context, token))
        self.timers.add(timer)
        timer.add_done_callback(self.timers.discard)

    async def _expire(self, context, token: str) -> None:
        await asyncio.sleep(self.undo_seconds)
        entry = self.undo.pop(token, None)
        if entry:
            await self._edit(context, entry["message_id"], None)

    async def on_callback(self, update, context) -> None:
        if not self._mine(update):
            return
        query = update.callback_query
        token = query.data.split(":")[-1]
        if token in self.running:
            await query.answer(RUNNING)
            return
        p = self.undo.pop(token, None)  # preso prima di ogni await: un doppio tocco non annulla due volte
        if not p:
            await query.answer(STALE)
            card = getattr(query.message, "text", None)
            await self._edit(context, query.message.message_id, cards.fit(f"{GONE}\n\n{card}") if card else GONE)
            return
        self.running.add(token)
        try:
            with contextlib.suppress(Exception):  # solo la rotellina del bottone: se fallisce si annulla comunque
                await query.answer(RUNNING)
            await self._rollback(context, token, p)
        finally:
            self.running.discard(token)

    async def _rollback(self, context, token: str, p: dict) -> None:
        kind = p["kind"]
        try:
            if kind == "exp":
                await asyncio.to_thread(self.remove_expenses, p["items"])
                failed = []
            else:
                results = await asyncio.to_thread(self.apply_pillars, p["items"])
                failed = [f"• {label} — {msg}" for label, ok, msg in results if not ok]
        except Exception as e:
            log.warning("rollback %s non riuscito: %s", kind, e)
            self._log(p["text"], p["tools"], [kind], "error")
            if isinstance(e, TimeoutError) and kind == "exp":  # lock del sync: non è cambiato nulla
                self._offer_undo(context, token, p)
            failure = f"⚠️ ROLLBACK NON FATTO: {e}\n{self._hint(kind, p['items'], e)}"
            retry = cards.undo_keyboard(kind, token) if token in self.undo else None
            await self._edit(context, p["message_id"], cards.fit(f"{failure}\n\n{p['card']}"), retry)
            return
        outcome = "⚠️ ROLLBACK FATTO SOLO IN PARTE:\n" + "\n".join(failed) if failed else UNDONE
        await self._edit(context, p["message_id"], cards.fit(f"{outcome}\n\n{p['card']}"))
        self._log(p["text"], p["tools"], [kind], "undone")

    async def on_new(self, update, context) -> None:
        if not self._mine(update):
            return
        self.state.reset()
        await self._send(context, "🆕 Nuova conversazione.")


def build_application(token: str, bot: ChatBot) -> Application:
    # concurrent_updates: senza, gli update sono in fila e la risposta "sto ancora rispondendo" non arriva mai.
    app = Application.builder().token(token).concurrent_updates(True).build()
    app.add_handler(CommandHandler("nuova", bot.on_new))
    app.add_handler(CallbackQueryHandler(bot.on_callback))
    content = (filters.TEXT & ~filters.COMMAND) | filters.PHOTO
    app.add_handler(MessageHandler(content & filters.UpdateType.MESSAGE, bot.on_message))
    return app
