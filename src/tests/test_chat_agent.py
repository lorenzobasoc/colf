import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest

from colf.chat.agent import Agent, AgentError
from colf.chat.modules.base import Tool
from colf.chat.providers.base import AgentResult, ProviderError

from test_chat_tools import SPESA, Expenses, make_deps

pytestmark = pytest.mark.anyio
NOW = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)


class FakeProvider:
    def __init__(self, name="fake", session="s1", delay=0, error=None):
        self.name, self.session, self.delay, self.error, self.calls = name, session, delay, error, []

    async def run(self, message, system_prompt, tools, session, images=None):
        self.calls.append({"message": message, "system": system_prompt, "session": session, "images": images})
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        registra = next(t for t in tools if t.name == "registra")
        await registra.handler({"spese": [SPESA]})
        return AgentResult(text="fatto", session=self.session)


def deps(tmp_path, expenses=None):
    return make_deps(tmp_path, expenses=expenses)


async def test_session_saved_and_resumed(tmp_path):
    d, p = deps(tmp_path), FakeProvider()
    turn = await Agent(p, d, 5).run("cena 400 euro")
    assert turn.text == "fatto" and len(turn.proposals["exp"].items) == 1 and "pil" not in turn.proposals
    await Agent(p, d, 5).run("altro")
    assert [c["session"] for c in p.calls] == [None, "s1"]
    system = p.calls[0]["system"]
    assert "2026-12-09" in system and "fuso UTC" in system and "Food label" in system


async def test_images_reach_the_provider(tmp_path):
    d, p = deps(tmp_path), FakeProvider()
    await Agent(p, d, 5).run("cena", images=[b"a", b"b"])
    await Agent(p, d, 5).run("solo testo")
    assert [c["images"] for c in p.calls] == [[b"a", b"b"], None]


async def test_categories_down_turn_goes_on_without_expenses(tmp_path):
    d = deps(tmp_path, Expenses(fail=True))
    p = FakeProvider()
    turn = await Agent(p, d, 5).run("cena")
    assert turn.text == "fatto" and "Spese non disponibili" in p.calls[0]["system"]
    assert "Food label" not in p.calls[0]["system"]


async def test_session_reset_when_provider_changes(tmp_path):
    d = deps(tmp_path)
    await Agent(FakeProvider("a", "sa"), d, 5).run("x")
    other = FakeProvider("b", "sb")
    await Agent(other, d, 5).run("y")
    assert other.calls[0]["session"] is None


async def test_timeout_raises_agent_error(tmp_path):
    with pytest.raises(AgentError) as e:
        await Agent(FakeProvider(delay=1), deps(tmp_path), 0.05).run("x")
    assert "tempo" in e.value.user_message


async def test_provider_error_becomes_agent_error(tmp_path):
    with pytest.raises(AgentError) as e:
        await Agent(FakeProvider(error=ProviderError("Login richiesto")), deps(tmp_path), 5).run("x")
    assert e.value.user_message == "Login richiesto"


def test_agent_module_imports_no_provider_sdk():
    chat = Path(__file__).resolve().parents[1] / "colf" / "chat"
    for name in ("agent.py", "tools.py", "config.py", "bot.py", "prompt.md"):
        f = chat / name
        if f.exists():
            assert "claude_agent_sdk" not in f.read_text(encoding="utf-8"), name
    users = [f.relative_to(chat) for f in chat.rglob("*.py") if "claude_agent_sdk" in f.read_text(encoding="utf-8")]
    assert users == [Path("providers/claude_sdk.py")]


async def test_session_with_other_tools_not_resumed(tmp_path):
    d, p = deps(tmp_path), FakeProvider()
    d.state.set_session("fake:old_tool", "vecchia")
    await Agent(p, d, 5).run("x")
    assert p.calls[0]["session"] is None


async def test_module_context_receives_the_message_and_reads_are_recorded(tmp_path):
    class Recorder:
        key, write_field, write_schema, prompt, diary = "rec", "x", {}, "", True
        seen = []

        def tools(self):
            return [Tool("leggi_cose", "d", {"type": "object"}, lambda a: {"ok": True})]

        def context(self, message):
            self.seen.append(message)
            return "contesto del registratore"

    class Reader(FakeProvider):
        async def run(self, message, system_prompt, tools, session, images=None):
            self.calls.append({"system": system_prompt})
            await next(t for t in tools if t.name == "leggi_cose").handler({"anno": 2026})
            return AgentResult(text="ok", session="s7")

    d, p = deps(tmp_path), Reader()
    d.modules.append(Recorder())
    turn = await Agent(p, d, 5).run("cosa c'è?")
    assert Recorder.seen == ["cosa c'è?"] and "contesto del registratore" in p.calls[0]["system"]
    assert turn.reads == [("leggi_cose", {"anno": 2026})] and turn.session == "s7"


async def test_a_write_in_progress_finishes_even_if_the_turn_times_out(tmp_path):
    finished = []

    async def write(module, proposal):
        await asyncio.sleep(0.2)
        finished.append(module.key)
        return "ok"

    with pytest.raises(AgentError):
        await Agent(FakeProvider(), deps(tmp_path), 0.1).run("cena", write=write)
    assert finished == ["exp"]
