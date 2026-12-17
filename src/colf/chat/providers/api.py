"""Fornitore via API HTTP in formato OpenAI chat completions (OpenRouter, OpenAI, Gemini, DeepSeek, Ollama...).

Quello che con la CLI fa l'SDK qui lo facciamo noi: il giro degli strumenti e la cronologia, un file per sessione."""
import base64
import json
import os
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from colf.chat.providers.base import AgentResult, ProviderError, ToolSpec


def sessions_dir() -> Path:
    return Path(os.environ.get("CHAT_STATE_PATH", "data/chat-state.json")).expanduser().parent / "chat-sessions"


def _path(session_id: str) -> Path | None:
    try:
        return sessions_dir() / f"{UUID(session_id)}.json"
    except ValueError:  # non è un id nostro: mai usarlo come percorso
        return None


def delete_session(session_id: str) -> None:
    path = _path(session_id)
    try:
        if path:
            path.unlink(missing_ok=True)
    except OSError:
        pass


def _load(session: str | None) -> tuple[str, list]:
    path = _path(session) if session else None
    try:
        if path:
            return session, json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    return str(uuid4()), []


def _save(session_id: str, history: list) -> None:
    path = _path(session_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False)
    os.replace(tmp, path)


def _user(message: str, images: list[bytes] | None) -> dict:
    if not images:
        return {"role": "user", "content": message}
    parts = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(i).decode()}}
             for i in images]
    return {"role": "user", "content": [*parts, {"type": "text", "text": message}]}


async def _call_tool(specs: dict[str, ToolSpec], function: dict) -> dict:
    spec = specs.get(function["name"])
    if not spec:
        return {"errore": f"strumento sconosciuto: {function['name']}"}
    try:
        args = json.loads(function.get("arguments") or "{}")
    except ValueError:
        args = None
    if not isinstance(args, dict):
        return {"errore": "argomenti non validi: serve un oggetto JSON"}
    return await spec.handler(args)


class ApiProvider:
    def __init__(self, settings: dict, transport: httpx.AsyncBaseTransport | None = None):
        self.settings, self.transport = settings, transport
        # Modello e URL nel nome: una sessione nata con un altro modello non si riprende.
        self.name = f"api:{settings.get('base_url')}:{settings.get('model')}"

    def _client(self) -> httpx.AsyncClient:
        env = self.settings.get("api_key_env")  # assente per gli endpoint senza key (Ollama)
        headers = {}
        if env:
            if not os.environ.get(env):
                raise ProviderError(f"Manca la variabile {env} con la key dell'API")
            headers["Authorization"] = f"Bearer {os.environ[env]}"
        return httpx.AsyncClient(base_url=self.settings["base_url"], headers=headers, transport=self.transport,
                                 timeout=float(self.settings.get("timeout_s", 120)))

    async def _complete(self, client: httpx.AsyncClient, messages: list, tools: list[ToolSpec], **extra) -> dict:
        body = {"model": self.settings["model"], "messages": messages, **extra}
        if tools:
            body["tools"] = [{"type": "function", "function": {
                "name": t.name, "description": t.description, "parameters": t.input_schema}} for t in tools]
        try:
            response = await client.post("chat/completions", json=body)
            response.raise_for_status()
            return response.json()["choices"][0]["message"]
        except httpx.HTTPStatusError as e:
            raise ProviderError(f"Errore dell'API del modello ({e.response.status_code}): controllare key, credito e modello") from e
        except httpx.HTTPError as e:
            raise ProviderError("API del modello non raggiungibile: riprova tra poco") from e
        except (ValueError, LookupError, TypeError) as e:
            raise ProviderError("L'API del modello ha dato una risposta non valida") from e

    async def run(self, message: str, system_prompt: str, tools: list[ToolSpec], session: str | None,
                  images: list[bytes] | None = None) -> AgentResult:
        session_id, history = _load(session)
        history.append(_user(message, images))
        specs = {t.name: t for t in tools}
        async with self._client() as client:
            for _ in range(int(self.settings.get("max_turns", 12))):
                reply = await self._complete(client, [{"role": "system", "content": system_prompt}, *history], tools)
                history.append(reply)
                calls = reply.get("tool_calls") or []
                done = False
                for call in calls:
                    result = await _call_tool(specs, call["function"])
                    history.append({"role": "tool", "tool_call_id": call["id"],
                                    "content": json.dumps(result, ensure_ascii=False, default=str)})
                    spec = specs.get(call["function"]["name"])
                    done |= bool(spec and spec.final and not result.get("errore") and not result.get("errori")
                                 and not result.get("continua"))
                if done or not calls:
                    _save(session_id, history)  # solo a turno riuscito: un errore non lascia file
                    return AgentResult("" if done else reply.get("content") or "", session_id)
        raise ProviderError("Richiesta troppo lunga da elaborare: prova a dividerla")

    async def ask(self, instructions: str, text: str, schema: dict) -> dict:
        async def unused(args: dict) -> dict:
            return args

        spec = ToolSpec("rispondi", "Consegna il risultato. Chiamalo una volta sola.", schema, unused)
        async with self._client() as client:
            reply = await self._complete(
                client, [{"role": "system", "content": f"{instructions}\nRispondi solo chiamando lo strumento `rispondi`."},
                         {"role": "user", "content": text}], [spec],
                tool_choice={"type": "function", "function": {"name": "rispondi"}})
        try:
            answer = json.loads(reply["tool_calls"][0]["function"]["arguments"])
        except (ValueError, LookupError, TypeError):
            answer = None
        if not isinstance(answer, dict):
            raise ProviderError("Il modello non ha restituito il risultato richiesto")
        return answer

    def delete_session(self, session_id: str) -> None:
        delete_session(session_id)
