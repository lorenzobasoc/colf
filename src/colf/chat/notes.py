"""Note collegate: un'interfaccia minima (`Notes`) e la sua implementazione su Notion (`NotionNotes`).
Il modulo della chat parla solo con `Notes`: un altro servizio di note si aggiunge implementandola."""
from dataclasses import dataclass
from typing import Callable, Protocol

from colf.http import json_client

EDITABLE = frozenset({"paragraph", "heading_1", "heading_2", "heading_3", "bulleted_list_item",
                      "numbered_list_item", "to_do", "quote", "callout", "toggle"})
MAX_TEXT = 2000  # limite di Notion per un frammento di testo


@dataclass(frozen=True)
class Block:
    id: str
    type: str
    text: str | None  # None: blocco non testuale (tabella, immagine…), non si modifica


class Notes(Protocol):
    def pages(self, query: str = "") -> list[tuple[str, str]]:
        """(id, titolo) delle note collegate, filtrate per testo se `query` non è vuota."""

    def blocks(self, page_id: str) -> list[Block]: ...

    def add(self, page_id: str, text: str, after: str | None, block_type: str = "paragraph") -> str:
        """Nuovo blocco (`block_type`, default paragrafo) dopo il blocco `after`, o in coda. Ritorna l'id del nuovo blocco."""

    def edit(self, block_id: str, block_type: str, text: str) -> None:
        """Sostituisce il testo del blocco (la formattazione interna si perde)."""

    def remove(self, block_id: str) -> None: ...


def _rich(text: str) -> dict:
    return {"rich_text": [{"type": "text", "text": {"content": text}}]}


class NotionNotes:
    def __init__(self, request: Callable):
        self.request = request

    @classmethod
    def from_env(cls, token: str) -> "NotionNotes":
        # error_detail spento: il corpo degli errori di Notion non deve arrivare nei log.
        return cls(json_client("https://api.notion.com",
                               {"Authorization": f"Bearer {token}", "Notion-Version": "2022-06-28"}))

    def pages(self, query: str = "") -> list[tuple[str, str]]:
        out, cursor = [], None
        while True:
            body = {"query": query, "filter": {"property": "object", "value": "page"}, "page_size": 100}
            if cursor:
                body["start_cursor"] = cursor
            r = self.request("POST", "/v1/search", body)
            for p in r["results"]:
                if p.get("parent", {}).get("type") == "database_id":
                    continue  # riga di un database (un progetto, una spesa…): è contenuto di una nota, non una nota
                title = next((t for t in p["properties"].values() if t["type"] == "title"), {"title": []})
                out.append((p["id"], "".join(x["plain_text"] for x in title["title"]) or "(senza titolo)"))
            if not r.get("has_more"):
                return out
            cursor = r["next_cursor"]

    def blocks(self, page_id: str) -> list[Block]:
        out, path = [], f"/v1/blocks/{page_id}/children?page_size=100"
        while True:
            r = self.request("GET", path)
            for b in r["results"]:
                t = b["type"]
                text = "".join(x["plain_text"] for x in b[t]["rich_text"]) if t in EDITABLE else None
                out.append(Block(b["id"], t, text))
            if not r.get("has_more"):
                return out
            path = f"/v1/blocks/{page_id}/children?page_size=100&start_cursor={r['next_cursor']}"

    def add(self, page_id: str, text: str, after: str | None, block_type: str = "paragraph") -> str:
        body = {"children": [{"object": "block", "type": block_type, block_type: _rich(text)}]}
        if after:
            body["after"] = after
        return self.request("PATCH", f"/v1/blocks/{page_id}/children", body)["results"][0]["id"]

    def edit(self, block_id: str, block_type: str, text: str) -> None:
        self.request("PATCH", f"/v1/blocks/{block_id}", {block_type: _rich(text)})

    def remove(self, block_id: str) -> None:
        self.request("DELETE", f"/v1/blocks/{block_id}")
