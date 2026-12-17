import asyncio
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from paper_trail import Memory

from colf.chat import cards
from colf.chat.agent import AgentError, Turn
from colf.chat.modules.base import Proposal
from colf.chat.bot import BUSY, ChatBot, build_application
from colf.chat.pillars import PillarsChange
from colf.chat.state import ChatState

pytestmark = pytest.mark.anyio
CHAT = 42
NOW = datetime(2026, 12, 9, 5, 0, tzinfo=timezone.utc)
ITEM = {"date": "2026-12-09", "description": "cena @mario", "category": "Food label", "personal_eur": "5.50",
        "shared_eur": "0.00", "shared": False, "amount": "200", "currency": "USD"}
ENTRY = {"change": PillarsChange("drink", date(2026, 12, 9), {"drink_id": 1, "count": 2}),
         "label": "🍺 Birra 330 ml: da 0 a 2", "before": 0}


def turn(text="ok", exp=None, exp_err=(), pil=None, pil_err=(), tools=()):
    proposals = {k: Proposal(items, list(errors)) for k, items, errors in (("exp", exp, exp_err), ("pil", pil, pil_err))
                 if items is not None or errors}
    return Turn(text, proposals, list(tools))


class FakeModule:
    """Un modulo qualunque: la chat non sa cosa c'è dietro."""
    write_field, write_schema, prompt = "x", {}, ""

    def __init__(self, key, env, title):
        self.key, self.env, self.title = key, env, title

    def tools(self):
        return []

    def context(self, message):
        return ""

    diary = True

    def expired(self, undo):
        self.env.expired.append((self.key, undo))

    def write(self, items):
        if self.env.write_error:
            raise self.env.write_error
        self.env.written.append((self.key, items))
        return [("ok", True, "ok") for _ in items]

    def card(self, items, results, errors):
        return cards.fit(f"{self.title}\n" + "\n".join(f"✅ {r[0]}" for r in results))

    def undo_items(self, items):
        return items

    def rollback(self, undo):
        if self.env.rollback_error:
            raise self.env.rollback_error
        self.env.rolled_back.append((self.key, undo))
        return []

    def hint(self, error):
        return "Controlla prima di riprovare."

    def retryable(self, error):
        return isinstance(error, TimeoutError)


class FakeAgent:
    def __init__(self, *results):
        self.results, self.calls, self.images, self.gate = list(results), [], [], None

    async def run(self, message, images=None, write=None):
        self.calls.append(message)
        self.images.append(images)
        if self.gate:
            await self.gate.wait()
        r = self.results.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class FakeBot:
    def __init__(self):
        self.sent, self.edits, self.actions, self.next_id = [], [], [], 100
        self.documents = []

    async def send_message(self, chat_id, text, reply_markup=None, parse_mode=None):
        self.next_id += 1
        self.sent.append({"chat_id": chat_id, "text": text, "markup": reply_markup, "id": self.next_id})
        return SimpleNamespace(message_id=self.next_id)

    async def edit_message_text(self, text, chat_id, message_id, reply_markup=None):
        self.edits.append({"id": message_id, "text": text, "markup": reply_markup})

    async def edit_message_reply_markup(self, chat_id, message_id, reply_markup=None):
        self.edits.append({"id": message_id, "text": None, "markup": reply_markup})

    async def send_chat_action(self, chat_id, action):
        self.actions.append(action)

    async def send_document(self, chat_id, document, filename):
        self.documents.append((filename, document))


class Query:
    def __init__(self, data, message_id):
        self.data, self.message, self.answers = data, SimpleNamespace(message_id=message_id), []

    async def answer(self, text=None, **kw):
        self.answers.append(text)


def msg(text, chat=CHAT):
    return SimpleNamespace(effective_chat=SimpleNamespace(id=chat),
                           message=SimpleNamespace(text=text, photo=(), caption=None, media_group_id=None),
                           callback_query=None)


class File:
    def __init__(self, data):
        self.data = data

    async def download_as_bytearray(self):
        return bytearray(self.data)


class Photo:
    def __init__(self, data, fetched):
        self.data, self.fetched = data, fetched

    async def get_file(self):
        self.fetched.append(self.data)
        return File(self.data)


def photo_msg(data, group=None, caption=None, fetched=None):
    update = msg(None)
    update.message.photo = [Photo(data, [] if fetched is None else fetched)]
    update.message.media_group_id, update.message.caption = group, caption
    return update


def cb(data, message_id, chat=CHAT):
    return SimpleNamespace(effective_chat=SimpleNamespace(id=chat), message=None, callback_query=Query(data, message_id))


class Env:
    def __init__(self, tmp_path, *results, commit_error=None, remove_error=None, undo_seconds=60, album_wait=0,
                 ask=None, memory=True, now=lambda: NOW):
        self.agent = FakeAgent(*results)
        self.written, self.rolled_back, self.expired = [], [], []
        self.state = ChatState(tmp_path / "state.json")
        self.memory = Memory(tmp_path / "m.sqlite", now) if memory else None
        self.tg = FakeBot()
        self.ctx = SimpleNamespace(bot=self.tg, chat_data={})
        self.write_error, self.rollback_error = commit_error, remove_error
        modules = [FakeModule("exp", self, "💸 Spese"), FakeModule("pil", self, "📋 Pillars · oggi")]
        self.bot = ChatBot(self.agent, modules, self.state, CHAT, self.memory, ask=ask, now=now,
                           undo_seconds=undo_seconds, album_wait=album_wait)

    @property
    def committed(self):
        return [i for k, i in self.written if k == "exp"]

    @property
    def removed(self):
        return [i for k, i in self.rolled_back if k == "exp"]

    @property
    def remove_error(self):
        return self.rollback_error

    @remove_error.setter
    def remove_error(self, v):
        self.rollback_error = v

    def cards(self):
        return [m for m in self.tg.sent if m["markup"] is not None]

    async def tap(self, card):
        q = cb(card["markup"].inline_keyboard[0][0].callback_data, card["id"])
        await self.bot.on_callback(q, self.ctx)
        return q.callback_query.answers


async def test_other_chat_ids_ignored(tmp_path):
    e = Env(tmp_path, turn())
    await e.bot.on_message(msg("ciao", chat=7), e.ctx)
    await e.bot.on_callback(cb("exp:undo:x", 1, chat=7), e.ctx)
    await e.bot.on_new(msg("/nuova", chat=7), e.ctx)
    assert e.agent.calls == [] and e.tg.sent == [] and e.tg.edits == []


async def test_busy_while_agent_running(tmp_path):
    e = Env(tmp_path, turn("primo"))
    e.agent.gate = asyncio.Event()
    first = asyncio.create_task(e.bot.on_message(msg("uno"), e.ctx))
    await asyncio.sleep(0.01)
    await e.bot.on_message(msg("due"), e.ctx)
    assert e.tg.sent[-1]["text"] == "⏳ Sto ancora rispondendo…"
    assert "typing" in e.tg.actions
    e.agent.gate.set()
    await first
    assert e.agent.calls == ["uno"] and e.tg.sent[-1]["text"] == "primo"


async def test_writes_immediately_and_offers_rollback(tmp_path):
    e = Env(tmp_path, turn("ecco", exp=[ITEM], pil=[ENTRY]))
    await e.bot.on_message(msg("cena 200 euro, 2 birre"), e.ctx)
    assert [k for k, _ in e.written] == ["exp", "pil"]
    exp, pil = e.cards()
    assert exp["text"].startswith("💸 Spese") and pil["text"].startswith("📋 Pillars · oggi")
    assert [b.text for b in exp["markup"].inline_keyboard[0]] == ["↩️ Rollback"]


async def test_rollback_expenses_once(tmp_path):
    e = Env(tmp_path, turn(exp=[ITEM]))
    await e.bot.on_message(msg("cena"), e.ctx)
    card = e.cards()[0]
    await e.tap(card)
    assert e.removed == e.committed
    final = e.tg.edits[-1]
    assert final["id"] == card["id"] and final["markup"] is None and final["text"].startswith("↩️ ROLLBACK FATTO")
    assert await e.tap(card) == ["Non si può più annullare."] and len(e.removed) == 1


async def test_rollback_calls_the_module_that_wrote(tmp_path):
    e = Env(tmp_path, turn(pil=[ENTRY]))
    await e.bot.on_message(msg("2 birre"), e.ctx)
    await e.tap(e.cards()[0])
    assert e.rolled_back == [("pil", [ENTRY])] and "ROLLBACK FATTO" in e.tg.edits[-1]["text"]


async def test_rollback_button_expires(tmp_path):
    e = Env(tmp_path, turn(exp=[ITEM]), undo_seconds=0.01)
    await e.bot.on_message(msg("cena"), e.ctx)
    card = e.cards()[0]
    await asyncio.sleep(0.05)
    assert e.tg.edits == [{"id": card["id"], "text": None, "markup": None}]
    assert await e.tap(card) == ["Non si può più annullare."] and e.removed == []


async def test_errors_only_are_reported(tmp_path):
    e = Env(tmp_path, turn("", exp_err=["pizza: data nel futuro"]))
    await e.bot.on_message(msg("pizza domani"), e.ctx)
    assert "data nel futuro" in e.tg.sent[-1]["text"] and e.committed == [] and e.cards() == []


async def test_failed_write_has_no_rollback(tmp_path):
    e = Env(tmp_path, turn(exp=[ITEM]), commit_error=RuntimeError("read timeout"))
    await e.bot.on_message(msg("cena"), e.ctx)
    assert "Controlla prima di riprovare" in e.tg.sent[-1]["text"] and e.cards() == []


async def test_rollback_blocked_by_sync_can_be_retried(tmp_path):
    e = Env(tmp_path, turn(exp=[ITEM]), remove_error=TimeoutError("Foglio occupato, riprova tra poco"))
    await e.bot.on_message(msg("cena"), e.ctx)
    card = e.cards()[0]
    await e.tap(card)
    assert e.tg.edits[-1]["text"].startswith("⚠️ ROLLBACK NON FATTO") and e.tg.edits[-1]["markup"] is not None
    e.remove_error = None
    await e.tap(card)
    assert len(e.removed) == 1


async def test_agent_error_message_and_lock_released(tmp_path):
    e = Env(tmp_path, AgentError("Errore di Claude: controllare login e limiti dell'abbonamento"), turn("di nuovo ok"))
    e.state.set_session("fake", "vecchia")
    await e.bot.on_message(msg("uno"), e.ctx)
    assert "controllare login" in e.tg.sent[-1]["text"]
    assert e.state.session_for("fake") is None
    await e.bot.on_message(msg("due"), e.ctx)
    assert e.agent.calls == ["uno", "due"] and e.tg.sent[-1]["text"] == "di nuovo ok"


async def test_long_answer_split(tmp_path):
    e = Env(tmp_path, turn("x" * 5000))
    await e.bot.on_message(msg("dimmi tutto"), e.ctx)
    assert [len(m["text"]) for m in e.tg.sent] == [4096, 904]


async def test_nuova_resets_session(tmp_path):
    e = Env(tmp_path)
    e.state.set_session("fake", "s1")
    await e.bot.on_new(msg("/nuova"), e.ctx)
    assert e.state.session_for("fake") is None and e.tg.sent


def diary(e):
    with e.memory.tx() as db:
        return [(r["type"], r["outcome"]) for r in db.execute("SELECT type, outcome FROM entries ORDER BY id")]


async def test_diary_records_message_answer_and_outcome(tmp_path):
    e = Env(tmp_path, turn(text="fatto", exp=[ITEM]))
    await e.bot.on_message(msg("cena 200 euro"), e.ctx)
    await e.tap(e.cards()[0])
    assert diary(e) == [("user", None), ("assistant", None), ("action", "undone")]


async def test_diary_records_reads_sdk_session_and_failed_writes(tmp_path):
    result = turn(text="", exp=[ITEM])
    result.reads, result.session = [("spese_mese", {"mese": 12})], "sdk-1"
    e = Env(tmp_path, result, commit_error=RuntimeError("giù"))
    await e.bot.on_message(msg("cena"), e.ctx)
    assert diary(e) == [("user", None), ("read", None), ("action", "error")]
    with e.memory.tx() as db:
        assert "sdk-1" in db.execute("SELECT sdk_ids FROM sessions").fetchone()[0]


async def test_what_was_searched_in_memory_is_not_kept(tmp_path):
    result = turn()
    result.reads = [("memoria_cerca", {"testo": "pesce", "dove": "ricordi"}), ("spese_mese", {"mese": 12})]
    e = Env(tmp_path, result)
    await e.bot.on_message(msg("cerca"), e.ctx)
    with e.memory.tx() as db:
        texts = [r["text"] for r in db.execute("SELECT text FROM entries WHERE type = 'read' ORDER BY id")]
    assert texts == ['memoria_cerca {"dove": "ricordi"}', 'spese_mese {"mese": 12}']


async def test_broken_memory_does_not_stop_the_chat(tmp_path, caplog):
    e = Env(tmp_path, turn(text="eccomi"))
    e.memory.close()
    await e.bot.on_message(msg("parola riservata"), e.ctx)
    assert e.tg.sent[-1]["text"] == "eccomi" and "parola riservata" not in caplog.text


async def test_without_memory_an_idle_conversation_still_restarts(tmp_path):
    clock = [NOW]
    e = Env(tmp_path, turn(), turn(), turn(), memory=False, now=lambda: clock[0])
    await e.bot.on_message(msg("uno"), e.ctx)
    e.state.set_session("fake", "s1")
    clock[0] += timedelta(minutes=29)
    await e.bot.on_message(msg("due"), e.ctx)
    assert e.state.session_for("fake") == "s1"
    clock[0] += timedelta(minutes=31)
    await e.bot.on_message(msg("tre"), e.ctx)
    assert e.state.session_for("fake") is None


async def test_new_closes_the_memory_session(tmp_path):
    e = Env(tmp_path, turn())
    await e.bot.on_message(msg("ciao"), e.ctx)
    await e.bot.on_new(msg("/nuova"), e.ctx)
    with e.memory.tx() as db:
        assert db.execute("SELECT state FROM sessions").fetchone()[0] == "pending"


async def test_message_interrupts_extraction(tmp_path):
    started = asyncio.Event()

    async def slow(*_):
        started.set()
        await asyncio.sleep(60)

    e = Env(tmp_path, turn(), ask=slow)
    e.memory.message("user", "vecchia")
    e.memory.close_current()
    await e.bot.maintain(e.ctx)
    await started.wait()
    await asyncio.wait_for(e.bot.on_message(msg("ciao"), e.ctx), 2)
    assert e.bot.extraction is None and (tmp_path / "m.sqlite.bak").exists()


async def test_maintain_writes_the_cards(tmp_path):
    async def ask(*_):
        return {"titolo": "Sport", "di_cosa": "palestra", "importante": "", "in_sospeso": "", "approfondisci": "",
                "ricordi": []}

    e = Env(tmp_path, ask=ask)
    e.memory.message("user", "palestra")
    e.memory.close_current()
    await e.bot.maintain(e.ctx)
    await e.bot.extraction
    assert e.memory.search("palestra", where="sessioni")


async def test_ricordi_sends_the_page(tmp_path):
    e = Env(tmp_path)
    await e.bot.on_memories(msg("/ricordi"), e.ctx)
    [(name, document)] = e.tg.documents
    assert name == "ricordi.html" and b"Ricordi" in document


async def test_expired_rollback_tells_the_module(tmp_path):
    e = Env(tmp_path, turn(exp=[ITEM]), undo_seconds=0.01)
    await e.bot.on_message(msg("cena"), e.ctx)
    await asyncio.sleep(0.05)
    assert e.expired == [("exp", [ITEM])]


def test_build_application_concurrent():
    app = build_application("123:abc", ChatBot(FakeAgent(), [], None, CHAT))
    assert app.concurrent_updates > 1 and app.handlers


def test_edited_messages_not_handled():
    from telegram import Chat, Message, Update
    from telegram.ext import MessageHandler
    app = build_application("123:abc", ChatBot(FakeAgent(), [], None, CHAT))
    handler = next(h for h in app.handlers[0] if isinstance(h, MessageHandler))
    m = Message(1, datetime(2026, 12, 9, tzinfo=timezone.utc), Chat(CHAT, "private"), text="ciao")
    assert handler.check_update(Update(1, message=m))
    assert not handler.check_update(Update(2, edited_message=m))


async def test_only_typing_before_working(tmp_path):
    e = Env(tmp_path, turn("ok"))
    e.agent.gate = asyncio.Event()
    task = asyncio.create_task(e.bot.on_message(msg("ciao"), e.ctx))
    await asyncio.sleep(0.01)
    assert [m["text"] for m in e.tg.sent] == [] and "typing" in e.tg.actions
    e.agent.gate.set()
    await task


async def test_photo_is_downloaded_and_sent_to_agent(tmp_path):
    e = Env(tmp_path, turn("", pil=[ENTRY]))
    await e.bot.on_message(photo_msg(b"jpeg", caption="pranzo"), e.ctx)
    assert e.agent.calls == ["[foto] pranzo"] and e.agent.images == [[b"jpeg"]]
    assert len(e.tg.sent) == 1 and e.cards()


async def test_album_is_one_turn_with_both_images(tmp_path):
    e = Env(tmp_path, turn("ok"))
    await asyncio.gather(e.bot.on_message(photo_msg(b"1", "g1"), e.ctx),
                         e.bot.on_message(photo_msg(b"2", "g1", caption="cena"), e.ctx))
    assert e.agent.calls == ["[foto] cena"] and e.agent.images == [[b"1", b"2"]]
    assert BUSY not in [m["text"] for m in e.tg.sent]


async def test_two_albums_do_not_mix(tmp_path):
    e = Env(tmp_path, turn(), turn())
    await asyncio.gather(e.bot.on_message(photo_msg(b"A1", "ga", "A"), e.ctx),
                         e.bot.on_message(photo_msg(b"B1", "gb", "B"), e.ctx),
                         e.bot.on_message(photo_msg(b"A2", "ga"), e.ctx),
                         e.bot.on_message(photo_msg(b"B2", "gb"), e.ctx))
    assert sorted(e.agent.calls) == ["[foto] A", "[foto] B"]
    assert sorted(map(tuple, e.agent.images)) == [(b"A1", b"A2"), (b"B1", b"B2")]


async def test_album_busy_only_once_and_collected_before_check(tmp_path):
    e = Env(tmp_path, turn("primo"))
    e.agent.gate = asyncio.Event()
    first = asyncio.create_task(e.bot.on_message(msg("uno"), e.ctx))
    await asyncio.sleep(0.01)
    await asyncio.gather(e.bot.on_message(photo_msg(b"1", "g1"), e.ctx),
                         e.bot.on_message(photo_msg(b"2", "g1"), e.ctx))
    assert [m["text"] for m in e.tg.sent].count(BUSY) == 1 and e.agent.calls == ["uno"]
    e.agent.gate.set()
    await first


async def test_album_keeps_at_most_four_photos(tmp_path):
    e = Env(tmp_path, turn("ok"))
    fetched = []
    await asyncio.gather(*(e.bot.on_message(photo_msg(bytes([i]), "g1", fetched=fetched), e.ctx) for i in range(1, 7)))
    assert e.agent.images == [[bytes([i]) for i in range(1, 5)]] and fetched == [bytes([i]) for i in range(1, 5)]
    assert any("massimo 4" in m["text"] and "altre 2" in m["text"] for m in e.tg.sent)


async def test_rollback_after_restart_says_so_in_the_message(tmp_path):
    e = Env(tmp_path)
    q = cb("pil:undo:perso", 5)
    q.callback_query.message.text = "📋 Pillars · oggi"
    await e.bot.on_callback(q, e.ctx)
    edit = e.tg.edits[-1]
    assert edit["id"] == 5 and edit["markup"] is None
    assert edit["text"].startswith("⚠️ ROLLBACK NON FATTO") and "📋 Pillars · oggi" in edit["text"]


def test_to_html():
    from colf.chat.bot import to_html
    assert to_html("**ok** _sì_ `a<b` snake_case_x & 2*3") == "<b>ok</b> <i>sì</i> <code>a&lt;b</code> snake_case_x &amp; 2*3"


class WritingAgent:
    """Scrive durante il turno, poi risponde o fallisce."""

    def __init__(self, then):
        self.then, self.outcome = then, None

    async def run(self, message, images=None, write=None):
        module = SimpleNamespace(key="exp", diary=True)
        self.outcome = await write(self.env.bot.modules["exp"], Proposal([ITEM], []))
        if isinstance(self.then, Exception):
            raise self.then
        return self.then


async def test_write_during_the_turn_then_text(tmp_path):
    e = Env(tmp_path)
    e.bot.agent = agent = WritingAgent(turn("questo mese sei a 300"))
    agent.env = e
    await e.bot.on_message(msg("cena, e a quanto sono?"), e.ctx)
    card, answer = e.tg.sent
    assert card["markup"] is not None and answer["text"] == "questo mese sei a 300"
    assert agent.outcome == card["text"] and e.committed == [[ITEM]]


async def test_error_after_a_write_warns_not_to_repeat_it(tmp_path):
    e = Env(tmp_path)
    e.bot.agent = agent = WritingAgent(AgentError("Nessuna risposta in tempo"))
    agent.env = e
    await e.bot.on_message(msg("cena"), e.ctx)
    assert "non ripetere" in e.tg.sent[-1]["text"]
