import asyncio
import json

import httpx
import pytest

from colf.chat import config, providers
from colf.chat.providers import api
from colf.chat.providers.base import ProviderError, ToolSpec

SETTINGS = {"base_url": "https://llm.test/v1/", "model": "m1", "api_key_env": "TEST_LLM_KEY", "max_turns": 3}


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("CHAT_STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setenv("TEST_LLM_KEY", "segreta")


def call(name, args, id="c1"):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": id, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}]}


def say(text):
    return {"role": "assistant", "content": text}


def make(*replies, status=200):
    sent, queue = [], list(replies)

    def handler(request):
        assert str(request.url) == "https://llm.test/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer segreta"
        sent.append(json.loads(request.content))
        return httpx.Response(status, json={"choices": [{"message": queue.pop(0)}]})

    return api.ApiProvider(SETTINGS, transport=httpx.MockTransport(handler)), sent


def tool(name="leggi", final=False, result=None):
    calls = []

    async def handler(args):
        calls.append(args)
        return result or {"ok": 1}

    return ToolSpec(name, "d", {"type": "object"}, handler, final), calls


def run(p, tools=(), session=None, images=None, message="ciao"):
    return asyncio.run(p.run(message, "sys", list(tools), session, images=images))


def test_tool_loop():
    spec, calls = tool()
    p, sent = make(call("leggi", {"mese": 3}), say("fatto"))
    assert run(p, [spec]).text == "fatto"
    assert calls == [{"mese": 3}]
    assert sent[1]["messages"][-1] == {"role": "tool", "tool_call_id": "c1", "content": '{"ok": 1}'}


def test_final_tool_ends_the_turn():
    spec, _ = tool(final=True)
    p, sent = make(call("leggi", {}))
    assert run(p, [spec]).text == "" and len(sent) == 1


def test_failed_final_tool_goes_back_to_the_model():
    spec, _ = tool(final=True, result={"errori": ["no"]})
    p, _ = make(call("leggi", {}), say("non riesco"))
    assert run(p, [spec]).text == "non riesco"


def test_max_turns():
    spec, _ = tool()
    p, _ = make(*[call("leggi", {})] * 3)
    with pytest.raises(ProviderError, match="troppo lunga"):
        run(p, [spec])


def test_session_resumes_without_storing_the_system_prompt():
    p, sent = make(say("uno"), say("due"))
    first = run(p)
    assert run(p, session=first.session, message="ancora").session == first.session
    assert [m["role"] for m in sent[1]["messages"]] == ["system", "user", "assistant", "user"]


def test_images():
    p, sent = make(say("ok"))
    run(p, images=[b"jpg"])
    assert sent[0]["messages"][1]["content"][0]["image_url"]["url"] == "data:image/jpeg;base64,anBn"


def test_http_error():
    p, _ = make(say("x"), status=429)
    with pytest.raises(ProviderError, match="429"):
        run(p)


def test_missing_key(monkeypatch):
    monkeypatch.delenv("TEST_LLM_KEY")
    p, _ = make()
    with pytest.raises(ProviderError, match="TEST_LLM_KEY"):
        run(p)


def test_ask_leaves_nothing_on_disk():
    p, sent = make(call("rispondi", {"a": 1}))
    assert asyncio.run(p.ask("istr", "testo", {"type": "object"})) == {"a": 1}
    assert not list(api.sessions_dir().glob("*"))


def test_delete_session_rejects_paths(tmp_path):
    victim = tmp_path / "vittima.json"
    victim.write_text("{}")
    api.delete_session("../vittima")
    assert victim.exists()


def test_any_backend_deletes_sessions_of_the_others(monkeypatch):
    p, _ = make(say("uno"))
    session = run(p).session
    cfg = config.ChatConfig(agent={"provider": "claude-agent-sdk"}, router={})
    config.build_agent_provider(cfg).delete_session(session)
    assert not (api.sessions_dir() / f"{session}.json").exists()


def test_use_selects_a_profile(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[agent]\nuse = "b"\ntimeout_s = 9\n[agent.a]\nprovider = "claude-agent-sdk"\n'
                    '[agent.b]\nprovider = "api"\nmodel = "m2"\n[router]\nprovider = "none"\n')
    cfg = config.load(path)
    assert cfg.agent == {"timeout_s": 9, "provider": "api", "model": "m2"}
    assert "api" in providers.AGENTS


def test_unknown_profile(tmp_path):
    path = tmp_path / "c.toml"
    path.write_text('[agent]\nuse = "boh"\n[agent.a]\nprovider = "api"\n[router]\nprovider = "none"\n')
    with pytest.raises(ValueError, match="boh"):
        config.load(path)


def test_final_tool_can_let_the_turn_go_on():
    spec, _ = tool(final=True, result={"continua": True})
    p, _ = make(call("leggi", {}), say("ecco il totale"))
    assert run(p, [spec]).text == "ecco il totale"
