"""Fornitore Claude Agent SDK (abbonamento claude.ai). Unico modulo che importa claude_agent_sdk."""
import asyncio
import base64
import json
import os
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

import claude_agent_sdk as sdk

from colf.chat.providers.base import AgentResult, ProviderError, ToolSpec
from colf.chat.tools import clean

SERVER = "colf"


def ensure_subscription(binary="claude", runner=subprocess.run) -> None:
    """Solo login claude.ai della CLI: ValueError con configurazioni API o senza abbonamento."""
    if any(os.environ.get(key) for key in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
            "ANTHROPIC_BASE_URL", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")):
        raise ValueError("Configurazione API presente: richiesto login Claude con abbonamento")
    status = runner([binary, "--setting-sources", "", "auth", "status", "--json"],
                    text=True, capture_output=True, timeout=30)
    auth = json.loads(status.stdout) if status.returncode == 0 else {}
    if not auth.get("loggedIn") or auth.get("authMethod") != "claude.ai" or auth.get("apiProvider", "firstParty") != "firstParty":
        raise ValueError("Richiesto login Claude Code con abbonamento: eseguire claude auth login")


def _sdk_tool(spec: ToolSpec, done: list | None = None) -> sdk.SdkMcpTool:
    async def handler(args: dict) -> dict:
        result = await spec.handler(args)
        if done is not None and spec.final and not result.get("errore") and not result.get("errori") and not result.get("continua"):
            done.append(spec.name)
        out = {"content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, default=str)}]}
        if isinstance(result, dict) and "errore" in result:
            out["is_error"] = True
        return out
    return sdk.tool(spec.name, spec.description, spec.input_schema)(handler)


def _neutral(message: str) -> str:
    """La CLI legge i file citati con @percorso e tratta "/..." iniziale come comando: un carattere invisibile li spegne."""
    message = message.replace("@", "@\u200b")
    return "\u200b" + message if message.lstrip().startswith("/") else message


async def _with_images(text: str, images: list[bytes]):
    content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                            "data": base64.b64encode(image).decode()}} for image in images]
    yield {"type": "user", "parent_tool_use_id": None, "message": {"role": "user", "content": [
        *content, {"type": "text", "text": text}]}}


def _cwd() -> Path:
    """Cartella vuota e fissa: niente hook o CLAUDE.md di progetto, e le sessioni (salvate per cartella) si riprendono."""
    cwd = Path(tempfile.gettempdir()) / "colf-chat-agent"
    cwd.mkdir(mode=0o700, exist_ok=True)
    return cwd


def _result_error(subtype: str | None) -> ProviderError:
    if subtype == "error_max_turns":
        return ProviderError("Richiesta troppo lunga da elaborare: prova a dividerla")
    return ProviderError("Errore di Claude: controllare login e limiti dell'abbonamento")


def delete_session(session_id: str) -> None:
    try:
        sdk.delete_session(session_id, directory=str(_cwd()))
    except (OSError, ValueError):  # FileNotFoundError compresa: non c'è niente da cancellare
        pass


class ClaudeSdkProvider:
    name = "claude-agent-sdk"

    def __init__(self, settings: dict, query_fn=sdk.query, cli_path: str | None = None, runner=subprocess.run):
        self.settings, self.query_fn, self.runner = settings, query_fn, runner
        self.cli_path = cli_path or os.environ.get("CLAUDE_BIN", "claude")

    async def run(self, message: str, system_prompt: str, tools: list[ToolSpec], session: str | None,
                  images: list[bytes] | None = None, session_id: str | None = None) -> AgentResult:
        try:
            await asyncio.to_thread(ensure_subscription, self.cli_path, self.runner)
        except ValueError as e:
            raise ProviderError(str(e)) from e
        except (OSError, subprocess.SubprocessError) as e:
            raise ProviderError("Claude Code non disponibile sul server: controllare installazione e login") from e
        cwd = _cwd()
        done: list[str] = []  # strumenti finali riusciti

        async def stop_when_done(*_) -> dict:
            return {"continue_": False, "stopReason": "fatto"} if done else {}

        final = [f"mcp__{SERVER}__{t.name}" for t in tools if t.final]
        # Id di una sessione nuova deciso qui: se il turno fallisce nessuno lo saprebbe, e il suo file resterebbe.
        new_id = session_id or (str(uuid4()) if session is None else None)
        options = sdk.ClaudeAgentOptions(
            hooks={"PostToolUse": [sdk.HookMatcher(matcher=name, hooks=[stop_when_done]) for name in final]},
            effort=self.settings.get("effort"),
            tools=[],  # nessuno strumento interno di Claude Code (file, bash, web)
            mcp_servers={SERVER: sdk.create_sdk_mcp_server(SERVER, tools=[_sdk_tool(t, done) for t in tools])},
            allowed_tools=[f"mcp__{SERVER}__{t.name}" for t in tools],
            strict_mcp_config=True, permission_mode="dontAsk", setting_sources=[],
            system_prompt=system_prompt, model=self.settings.get("model"), max_turns=self.settings.get("max_turns"),
            resume=session, session_id=new_id, cwd=str(cwd), cli_path=self.cli_path)
        texts, result, failed = [], None, True
        try:
            prompt = _neutral(message)
            if images:
                prompt = _with_images(prompt, images)
            async for msg in self.query_fn(prompt=prompt, options=options):
                if isinstance(msg, sdk.AssistantMessage):
                    texts = [b.text for b in msg.content if isinstance(b, sdk.TextBlock)] or texts
                elif isinstance(msg, sdk.ResultMessage):
                    result = msg
            failed = result is None or result.is_error
        except sdk.ResultError as e:  # l'SDK rilancia dopo il ResultMessage d'errore
            raise _result_error(e.subtype) from e
        except Exception as e:  # ClaudeSDKError e anche Exception nude (es. timeout di initialize); non CancelledError
            raise ProviderError("Claude Code non disponibile: controllare login, limiti e versione CLI") from e
        finally:
            if failed and new_id and not session_id:  # quelli ricevuti li cancella chi chiama
                self.delete_session(new_id)
        if result is None:
            raise ProviderError("Claude non ha dato una risposta finale")
        if result.is_error:
            raise _result_error(result.subtype)
        text = "" if done else result.result or "\n".join(texts)  # a scrittura fatta parla il riepilogo del bot
        return AgentResult(text=text, session=result.session_id)

    async def ask(self, instructions: str, text: str, schema: dict) -> dict:
        """Una richiesta a sé con risposta in JSON secondo `schema`. La sessione non resta su disco."""
        answers: list[dict] = []

        async def answer(args: dict) -> dict:
            answers.append(clean(args))
            return {"ok": True}

        spec = ToolSpec("rispondi", "Consegna il risultato. Chiamalo una volta sola.", schema, answer, final=True)
        session_id = str(uuid4())  # deciso qui: va cancellata anche se la richiesta viene interrotta
        try:
            await self.run(text, f"{instructions}\nRispondi solo chiamando lo strumento `rispondi`.", [spec], None,
                           session_id=session_id)
        finally:
            self.delete_session(session_id)
        if not answers:
            raise ProviderError("Claude non ha restituito il risultato richiesto")
        return answers[-1]

    def delete_session(self, session_id: str) -> None:
        delete_session(session_id)
