"""Registro dei fornitori. Un fornitore nuovo = un file in questa cartella + una riga qui."""
from typing import Callable

from colf.chat.providers.api import ApiProvider
from colf.chat.providers.base import AgentProvider
from colf.chat.providers.claude_sdk import ClaudeSdkProvider

AGENTS: dict[str, Callable[[dict], AgentProvider]] = {"claude-agent-sdk": ClaudeSdkProvider, "api": ApiProvider}
ROUTERS = {"none": None}
