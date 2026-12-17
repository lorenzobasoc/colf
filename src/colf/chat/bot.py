"""Bot Telegram della chat: un agente alla volta, scrittura immediata, riepilogo con rollback per 2 minuti.

Neutro rispetto al fornitore: nessun import di SDK LLM qui."""
import asyncio
import contextlib
import html
import logging
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Callable

from telegram.constants import ChatAction
from telegram.error import BadRequest
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, MessageHandler, filters

from colf.chat import cards
from colf.chat.agent import AgentError
from colf.chat.modules.base import Module
from colf.chat.state import ChatState

log = logging.getLogger(__name__)


def to_html(text: str) -> str:
    """Markdown minimo (**grassetto**, _corsivo_, `codice`) in HTML di Telegram; il resto resta testo."""
    parts = re.split(r"(`[^`\n]+`)", html.escape(text, quote=False))
    for i, part in enumerate(parts):
        if i % 2:
            parts[i] = f"<code>{part[1:-1]}</code>"
        else:
            part = re.sub(r"\*\*(?=\S)(.+?)(?<=\S)\*\*", r"<b>\1</b>", part)
            parts[i] = re.sub(r"(?<![\w])_(?=\S)([^_\n]+?)(?<=\S)_(?!\w)", r"<i>\1</i>", part)
    return "".join(parts)
BUSY = "⏳ Sto ancora rispondendo…"
STALE = "Non si può più annullare."
GONE = "⚠️ ROLLBACK NON FATTO: tempo scaduto o bot riavviato. La modifica è ancora salvata."
UNDONE = "↩️ ROLLBACK FATTO: modifica annullata."
RUNNING = "⏳ Rollback in corso…"
UNDO_SECONDS = 120
ALBUM_WAIT = 1.5  # ponytail: finestra fissa; foto dell'album più distanti di così diventano due turni
MAX_PHOTOS = 4  # per album; le altre si ignorano
MAINTAIN_SECONDS = 300  # ogni quanto si cercano le conversazioni finite da riassumere
IDLE_WITHOUT_MEMORY = timedelta(minutes=30)  # con la memoria lo decide lei
NO_MEMORY = "⚠️ Memoria non disponibile."


class ChatBot:
    def __init__(self, agent, modules: list[Module], state: ChatState, chat_id: int, memory=None, ask=None,
                 forget_session: Callable[[str], None] = lambda s: None,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc), undo_seconds: float = UNDO_SECONDS,
                 album_wait: float = ALBUM_WAIT):
        self.agent, self.undo_seconds, self.album_wait = agent, undo_seconds, album_wait
        self.modules = {m.key: m for m in modules}
        self.state, self.chat_id, self.now = state, chat_id, now
        self.memory, self.ask, self.forget_session = memory, ask, forget_session
        self.extraction: asyncio.Task | None = None  # riassunto in corso: un messaggio lo interrompe
        self.last_message: datetime | None = None
        self.lock = asyncio.Lock()  # una richiesta all'agente alla volta
        self.albums: dict[str, list] = {}  # media_group_id -> messaggi dell'album in raccolta
        self.undo: dict[str, dict] = {}  # token -> scrittura annullabile; si perde al riavvio
        self.running: set[str] = set()  # token dei rollback in corso
        self.timers: set[asyncio.Task] = set()  # riferimenti, altrimenti il GC può fermare i task

    def _mine(self, update) -> bool:
        return update.effective_chat is not None and update.effective_chat.id == self.chat_id

    def _memo(self, method: str, *args):
        """Una chiamata alla memoria: se fallisce la chat va avanti. Nel log mai il testo dei messaggi."""
        if not self.memory:
            return None
        try:
            return getattr(self.memory, method)(*args)
        except Exception as e:
            log.warning("memoria: %s non riuscito (%s)", method, type(e).__name__)
            return None

    def _new_conversation(self) -> None:
        if self.memory:
            if self._memo("begin"):
                self.state.reset()
            return
        now = self.now()
        if self.last_message and now - self.last_message > IDLE_WITHOUT_MEMORY:
            self.state.reset()
        self.last_message = now

    async def _stop_extraction(self) -> None:
        """La chat ha la precedenza: due CLI di Claude insieme non ci stanno. La sessione resta da riassumere."""
        task, self.extraction = self.extraction, None
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _extract(self) -> None:
        try:
            while await self.memory.process(self.ask, self.forget_session):
                pass
        except Exception as e:
            log.warning("memoria: riassunto non riuscito (%s)", type(e).__name__)

    async def maintain(self, context) -> None:
        """Periodico: chiude le conversazioni ferme, fa la copia e scrive le schede mancanti."""
        if not self.memory or self.lock.locked() or (self.extraction and not self.extraction.done()):
            return
        self._memo("close_idle")
        self._memo("backup")
        if self.ask:
            self.extraction = asyncio.create_task(self._extract())

    async def _send(self, context, text: str, reply_markup=None, formatted: bool = False):
        if formatted:  # ponytail: se Telegram rifiuta l'HTML (tag spezzato dal taglio) si rimanda il testo semplice
            try:
                return await context.bot.send_message(chat_id=self.chat_id, text=to_html(text), parse_mode="HTML",
                                                      reply_markup=reply_markup)
            except BadRequest:
                log.warning("HTML rifiutato, invio come testo semplice")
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
        msg = update.message
        group = msg.media_group_id if msg.photo else None
        if group in self.albums:  # un'altra foto dell'album in raccolta: la prende il primo update
            self.albums[group].append(msg)
            return
        batch = [msg]
        if group:
            self.albums[group] = batch
            await asyncio.sleep(self.album_wait)  # la raccolta finisce prima del controllo BUSY
            del self.albums[group]
        await self._turn(context, batch)

    async def _turn(self, context, batch: list) -> None:
        """Un turno per un messaggio o per un album raccolto: le foto arrivano all'agente, i byte restano solo qui."""
        photos = [m.photo[-1] for m in batch if m.photo]  # l'ultima è la più grande
        caption = next((m.caption for m in batch if m.caption), "")
        text = f"[foto] {caption}".strip() if photos else batch[0].text
        if self.lock.locked():
            await self._send(context, BUSY)
            return
        async with self.lock:
            await self._stop_extraction()
            self._new_conversation()
            self._memo("message", "user", text)
            extra = len(photos) - MAX_PHOTOS
            if extra > 0:
                await self._send(context, f"⚠️ Ne accetto al massimo {MAX_PHOTOS} per album: ignorate le altre {extra}.")
            typing = asyncio.create_task(self._typing(context))
            writes = 0

            async def write(module: Module, proposal) -> str:
                nonlocal writes
                writes += 1
                return await self._write(context, module, proposal)

            try:
                images = []
                for photo in photos[:MAX_PHOTOS]:  # Telegram le comprime a JPEG, max 1280 px
                    file = await photo.get_file()
                    images.append(bytes(await file.download_as_bytearray()))
                turn = await self.agent.run(text, images or None, write=write)
            except Exception as e:
                if not isinstance(e, AgentError):
                    log.exception("errore imprevisto dell'agente")
                self.state.reset()  # una sessione da riprendere rotta fallirebbe per sempre
                note = "\nQuello che vedi qui sopra è già stato eseguito: non ripetere la richiesta per intero." if writes else ""
                await self._send(context, "⚠️ " + (e.user_message if isinstance(e, AgentError) else "Errore imprevisto: riprova.") + note)
                return
            finally:
                typing.cancel()
            if turn.session:
                self._memo("add_sdk_session", turn.session)
            for name, args in turn.reads:
                if name.startswith("memoria_"):  # il testo cercato ripeterebbe ciò che si vuole dimenticare
                    args = {k: v for k, v in args.items() if k != "testo"}
                self._memo("lookup", name, args)
            if turn.text:
                self._memo("message", "assistant", turn.text)
            for i in range(0, len(turn.text), cards.LIMIT):
                await self._send(context, turn.text[i:i + cards.LIMIT], formatted=True)
            for key, module in self.modules.items():
                if key in turn.proposals:
                    await self._write(context, module, turn.proposals[key])

    async def _write(self, context, module: Module, proposal) -> str:
        """Scrive subito e manda il riepilogo, con il rollback se qualcosa è stato scritto. Torna l'esito per il modello."""
        kind, items, errors = module.key, proposal.items, proposal.errors
        if items is None:
            if errors:
                await self._send(context, "⚠️ " + "\n".join(errors))
            return "\n".join(errors)
        try:
            results = await asyncio.to_thread(module.write, items)
            card = module.card(items, results, errors)
            undo = module.undo_items(items)
        except Exception as e:
            log.warning("scrittura %s non riuscita: %s", kind, e)
            if module.diary:
                self._memo("action", f"Scrittura non riuscita: {e}", "error")
            failure = f"⚠️ Scrittura non riuscita: {e}\n{module.hint(e)}"
            await self._send(context, failure)
            return failure
        entry = self._memo("action", card, "written") if module.diary else None
        if not undo:
            await self._send(context, card)
            return card
        token = secrets.token_urlsafe(8)
        sent = await self._send(context, card, cards.undo_keyboard(kind, token))
        self._offer_undo(context, token, {"kind": kind, "items": undo, "message_id": sent.message_id,
                                          "card": card, "entry": entry})
        return card

    def _offer_undo(self, context, token: str, entry: dict) -> None:
        self.undo[token] = entry
        timer = asyncio.create_task(self._expire(context, token))
        self.timers.add(timer)
        timer.add_done_callback(self.timers.discard)

    async def _expire(self, context, token: str) -> None:
        await asyncio.sleep(self.undo_seconds)
        entry = self.undo.pop(token, None)
        if not entry:
            return
        await self._edit(context, entry["message_id"], None)
        async with self.lock:  # mai in mezzo a un turno: chi dimentica riparte da una conversazione pulita
            try:
                await asyncio.to_thread(self.modules[entry["kind"]].expired, entry["items"])
            except Exception as e:
                log.warning("chiusura di %s non riuscita (%s)", entry["kind"], type(e).__name__)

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
        kind, module = p["kind"], self.modules[p["kind"]]
        try:
            results = await asyncio.to_thread(module.rollback, p["items"])
        except Exception as e:
            log.warning("rollback %s non riuscito: %s", kind, e)
            if module.retryable(e):  # non è cambiato nulla: il bottone resta
                self._offer_undo(context, token, p)
            failure = f"⚠️ ROLLBACK NON FATTO: {e}\n{module.hint(e)}"
            retry = cards.undo_keyboard(kind, token) if token in self.undo else None
            await self._edit(context, p["message_id"], cards.fit(f"{failure}\n\n{p['card']}"), retry)
            return
        failed = [f"• {label} — {msg}" for label, ok, msg in results if not ok]
        outcome = "⚠️ ROLLBACK FATTO SOLO IN PARTE:\n" + "\n".join(failed) if failed else UNDONE
        await self._edit(context, p["message_id"], cards.fit(f"{outcome}\n\n{p['card']}"))
        if p["entry"] and not failed:
            self._memo("set_outcome", p["entry"], "undone")

    async def on_new(self, update, context) -> None:
        if not self._mine(update):
            return
        self.state.reset()
        self._memo("close_current")
        await self._send(context, "🆕 Nuova conversazione.")

    async def on_memories(self, update, context) -> None:
        if not self._mine(update):
            return
        page = self._memo("html")
        if page is None:
            await self._send(context, NO_MEMORY)
            return
        await context.bot.send_document(chat_id=self.chat_id, document=page.encode(), filename="ricordi.html")


def build_application(token: str, bot: ChatBot) -> Application:
    # concurrent_updates: senza, gli update sono in fila e la risposta "sto ancora rispondendo" non arriva mai.
    app = Application.builder().token(token).concurrent_updates(True).build()
    app.add_handler(CommandHandler("nuova", bot.on_new))
    app.add_handler(CommandHandler("ricordi", bot.on_memories))
    if bot.memory and app.job_queue:
        app.job_queue.run_repeating(bot.maintain, interval=MAINTAIN_SECONDS, first=10)
    app.add_handler(CallbackQueryHandler(bot.on_callback))
    content = (filters.TEXT & ~filters.COMMAND) | filters.PHOTO
    app.add_handler(MessageHandler(content & filters.UpdateType.MESSAGE, bot.on_message))
    return app
