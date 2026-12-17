import asyncio
import base64
import json
import uuid
from types import SimpleNamespace

import claude_agent_sdk as sdk
import pytest

from colf.chat.providers.base import ProviderError, ToolSpec
from colf.chat.providers.claude_sdk import ClaudeSdkProvider

pytestmark = pytest.mark.anyio
SETTINGS = {"provider": "claude-agent-sdk", "model": "claude-sonnet-5-5", "max_turns": 12}
LOGGED = json.dumps({"loggedIn": True, "authMethod": "claude.ai", "apiProvider": "firstParty"})


def runner(*a, **kw):
    return SimpleNamespace(returncode=0, stdout=LOGGED)


async def echo(args):
    return {"eco": args["x"]}


SPEC = ToolSpec("eco", "Ripete x", {"type": "object", "properties": {"x": {"type": "string"}}, "required": ["x"]}, echo)


class FakeQuery:
    def __init__(self, messages=None, raise_after=None):
        self.options, self.raise_after = None, raise_after
        self.messages = messages if messages is not None else [
            sdk.AssistantMessage(content=[sdk.TextBlock(text="parziale")], model="m"),
            sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                              session_id="sess-9", result="Ecco la risposta")]

    def __call__(self, *, prompt, options):
        self.prompt, self.options = prompt, options

        async def gen():
            for m in self.messages:
                yield m
            if self.raise_after:
                raise self.raise_after
        return gen()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL",
              "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY"):
        monkeypatch.delenv(k, raising=False)


async def test_api_key_env_refused(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-x")
    q = FakeQuery()
    with pytest.raises(ProviderError) as e:
        await ClaudeSdkProvider(SETTINGS, query_fn=q, runner=runner).run("ciao", "sys", [SPEC], None)
    assert "abbonamento" in e.value.user_message and q.options is None


async def test_not_logged_in_refused():
    bad = lambda *a, **kw: SimpleNamespace(returncode=0, stdout='{"loggedIn":false}')
    with pytest.raises(ProviderError):
        await ClaudeSdkProvider(SETTINGS, query_fn=FakeQuery(), runner=bad).run("ciao", "sys", [SPEC], None)


async def test_toolspecs_registered_and_builtin_tools_off():
    q = FakeQuery()
    await ClaudeSdkProvider(SETTINGS, query_fn=q, runner=runner, cli_path="/opt/claude").run("ciao", "sys", [SPEC], "old")
    o = q.options
    assert o.tools == [] and o.allowed_tools == ["mcp__colf__eco"] and o.setting_sources == []
    assert o.strict_mcp_config and o.permission_mode == "dontAsk"
    assert o.model == "claude-sonnet-5-5" and o.max_turns == 12 and o.system_prompt == "sys"
    assert o.resume == "old" and o.cli_path == "/opt/claude" and o.cwd and q.prompt == "ciao"
    server = o.mcp_servers["colf"]
    assert server["type"] == "sdk" and server["name"] == "colf"


async def test_tool_wrapper_returns_json_text():
    from colf.chat.providers.claude_sdk import _sdk_tool
    t = _sdk_tool(SPEC)
    assert t.name == "eco" and t.input_schema == SPEC.input_schema
    out = await t.handler({"x": "è"})
    assert json.loads(out["content"][0]["text"]) == {"eco": "è"} and "is_error" not in out
    async def fails(args):
        return {"errore": "no"}
    out = await _sdk_tool(ToolSpec("f", "d", {"type": "object"}, fails)).handler({})
    assert out["is_error"] is True


async def test_returns_text_and_session_id():
    r = await ClaudeSdkProvider(SETTINGS, query_fn=FakeQuery(), runner=runner).run("ciao", "sys", [SPEC], None)
    assert r.text == "Ecco la risposta" and r.session == "sess-9"


async def test_result_error_and_sdk_error_become_provider_error():
    # come l'SDK reale: prima il ResultMessage d'errore, poi ResultError
    err = FakeQuery([sdk.ResultMessage(subtype="error_max_turns", duration_ms=1, duration_api_ms=1, is_error=True,
                                       num_turns=12, session_id="s")],
                    raise_after=sdk.ResultError("x", data={"subtype": "error_max_turns", "is_error": True}, exit_code=1))
    with pytest.raises(ProviderError, match="troppo lunga"):
        await ClaudeSdkProvider(SETTINGS, query_fn=err, runner=runner).run("ciao", "sys", [SPEC], None)

    bare = FakeQuery([], raise_after=Exception("Control request timeout: initialize"))
    with pytest.raises(ProviderError, match="non disponibile"):
        await ClaudeSdkProvider(SETTINGS, query_fn=bare, runner=runner).run("ciao", "sys", [SPEC], None)

    import asyncio
    with pytest.raises(asyncio.CancelledError):
        await ClaudeSdkProvider(SETTINGS, query_fn=FakeQuery([], raise_after=asyncio.CancelledError()),
                                runner=runner).run("ciao", "sys", [SPEC], None)

    def broken(**kw):
        raise sdk.CLINotFoundError("manca")
    with pytest.raises(ProviderError):
        await ClaudeSdkProvider(SETTINGS, query_fn=broken, runner=runner).run("ciao", "sys", [SPEC], None)


async def test_each_photo_is_an_image_block_before_the_text():
    q = FakeQuery()
    await ClaudeSdkProvider(SETTINGS, query_fn=q, runner=runner).run("cena", "s", [SPEC], None, images=[b"a", b"b"])
    [turn] = [m async for m in q.prompt]
    content = turn["message"]["content"]
    assert [c["type"] for c in content] == ["image", "image", "text"]
    assert [c["source"]["data"] for c in content[:2]] == [base64.b64encode(b"a").decode(), base64.b64encode(b"b").decode()]
    assert content[2]["text"] == "cena"


async def test_file_mentions_and_slash_commands_neutralised():
    q = FakeQuery()
    await ClaudeSdkProvider(SETTINGS, query_fn=q, runner=runner).run("leggi @/etc/secret.txt e @~/x", "s", [SPEC], None)
    assert "@/" not in q.prompt and "@~" not in q.prompt and q.prompt == "leggi @\u200b/etc/secret.txt e @\u200b~/x"
    await ClaudeSdkProvider(SETTINGS, query_fn=q, runner=runner).run(" /clear tutto", "s", [SPEC], None)
    assert q.prompt == "\u200b /clear tutto"


@pytest.fixture
def mcp_tools(monkeypatch):
    """The tools handed to the SDK, so the fake query can call them like the model would."""
    seen, real = [], sdk.create_sdk_mcp_server

    def capture(name, tools):
        seen[:] = tools
        return real(name, tools=tools)

    monkeypatch.setattr(sdk, "create_sdk_mcp_server", capture)
    return seen


@pytest.fixture
def deleted(monkeypatch):
    gone = []
    monkeypatch.setattr(sdk, "delete_session", lambda session_id, directory=None: gone.append((session_id, directory)))
    return gone


SCHEMA = {"type": "object", "properties": {"titolo": {"type": "string"}}, "required": ["titolo"]}


def calling(tools, args, then=None):
    async def query(*, prompt, options):
        query.options = options
        if args is not None:
            await tools[0].handler(args)
        if then:
            raise then
        yield sdk.ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=False, num_turns=1,
                                session_id=options.session_id, result="")
    return query


async def test_ask_returns_the_structured_answer_and_deletes_the_session(mcp_tools, deleted):
    q = calling(mcp_tools, {"titolo": "a @\u200bb", "lista": ["@\u200bc"]})
    out = await ClaudeSdkProvider(SETTINGS, query_fn=q, runner=runner).ask("istruzioni", "testo", SCHEMA)
    assert out == {"titolo": "a @b", "lista": ["@c"]}
    assert q.options.allowed_tools == ["mcp__colf__rispondi"] and mcp_tools[0].input_schema == SCHEMA
    assert q.options.system_prompt.startswith("istruzioni") and q.options.resume is None
    assert str(uuid.UUID(q.options.session_id)) == q.options.session_id
    assert deleted == [(q.options.session_id, q.options.cwd)]


async def test_ask_deletes_the_session_even_when_interrupted(mcp_tools, deleted):
    q = calling(mcp_tools, None, then=asyncio.CancelledError())
    with pytest.raises(asyncio.CancelledError):
        await ClaudeSdkProvider(SETTINGS, query_fn=q, runner=runner).ask("i", "t", SCHEMA)
    assert [s for s, _ in deleted] == [q.options.session_id]


async def test_ask_without_an_answer_is_an_error(mcp_tools, deleted):
    with pytest.raises(ProviderError):
        await ClaudeSdkProvider(SETTINGS, query_fn=calling(mcp_tools, None), runner=runner).ask("i", "t", SCHEMA)
    assert deleted


def test_delete_session_never_raises(monkeypatch):
    def missing(*a, **kw):
        raise FileNotFoundError("non c'è")
    monkeypatch.setattr(sdk, "delete_session", missing)
    ClaudeSdkProvider(SETTINGS, runner=runner).delete_session("x")


async def test_a_new_session_that_fails_is_deleted_a_resumed_one_is_kept(deleted):
    broken = FakeQuery([], raise_after=asyncio.CancelledError())
    provider = ClaudeSdkProvider(SETTINGS, query_fn=broken, runner=runner)
    with pytest.raises(asyncio.CancelledError):
        await provider.run("x", "s", [SPEC], None)
    assert [s for s, _ in deleted] == [broken.options.session_id]
    with pytest.raises(asyncio.CancelledError):
        await provider.run("x", "s", [SPEC], "vecchia")
    assert len(deleted) == 1 and broken.options.session_id is None


async def test_final_tool_can_let_the_turn_go_on():
    from colf.chat.providers.claude_sdk import _sdk_tool
    for result, stops in (({"continua": True}, False), ({"ok": 1}, True)):
        async def handler(args, result=result):
            return result
        done = []
        await _sdk_tool(ToolSpec("f", "d", {"type": "object"}, handler, final=True), done).handler({})
        assert bool(done) is stops
