from colf.chat import notes
from colf.chat.notes import Block, NotionNotes


def rt(text):
    return {"rich_text": [{"plain_text": text[:3]}, {"plain_text": text[3:]}]}


class FakeRequest:
    def __init__(self, *responses):
        self.calls, self.responses = [], list(responses)

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        return self.responses.pop(0) if self.responses else {}


def page(pid, title=None, prop="Name"):
    props = {prop: {"type": "title", "title": [{"plain_text": title}] if title else []}, "Tag": {"type": "select"}}
    return {"id": pid, "properties": props}


def test_pages_reads_title_property():
    fake = FakeRequest({"results": [page("p1", "Lista spesa", "Titolo"), page("p2")], "has_more": False})
    assert NotionNotes(fake).pages("spesa") == [("p1", "Lista spesa"), ("p2", "(senza titolo)")]
    assert fake.calls[0] == ("POST", "/v1/search", {
        "query": "spesa", "filter": {"property": "object", "value": "page"}, "page_size": 100})


def test_pages_skips_database_rows():
    row = {**page("r1", "un progetto"), "parent": {"type": "database_id", "database_id": "d1"}}
    fake = FakeRequest({"results": [page("p1", "Progetti"), row], "has_more": False})
    assert NotionNotes(fake).pages() == [("p1", "Progetti")]


def test_pages_follows_cursor():
    fake = FakeRequest({"results": [page("p1", "a")], "has_more": True, "next_cursor": "c1"},
                       {"results": [page("p2", "b")], "has_more": False})
    assert NotionNotes(fake).pages() == [("p1", "a"), ("p2", "b")]
    assert fake.calls[1][2]["start_cursor"] == "c1"


def test_blocks_text_and_non_text_and_cursor():
    fake = FakeRequest(
        {"results": [{"id": "b1", "type": "paragraph", "paragraph": rt("uno due")}],
         "has_more": True, "next_cursor": "c1"},
        {"results": [{"id": "b2", "type": "table", "table": {}}], "has_more": False})
    assert NotionNotes(fake).blocks("p1") == [Block("b1", "paragraph", "uno due"), Block("b2", "table", None)]
    assert fake.calls[0][:2] == ("GET", "/v1/blocks/p1/children?page_size=100")
    assert fake.calls[1][1] == "/v1/blocks/p1/children?page_size=100&start_cursor=c1"


def test_add_edit_remove_payloads():
    fake = FakeRequest()
    fake.responses = [{"results": [{"id": "new"}]}] * 2
    n = NotionNotes(fake)
    assert n.add("p1", "ciao", None) == "new"
    n.add("p1", "ciao", "b1")
    n.edit("b1", "to_do", "x")
    n.remove("b1")
    para = {"object": "block", "type": "paragraph",
            "paragraph": {"rich_text": [{"type": "text", "text": {"content": "ciao"}}]}}
    assert fake.calls == [
        ("PATCH", "/v1/blocks/p1/children", {"children": [para]}),
        ("PATCH", "/v1/blocks/p1/children", {"children": [para], "after": "b1"}),
        ("PATCH", "/v1/blocks/b1", {"to_do": {"rich_text": [{"type": "text", "text": {"content": "x"}}]}}),
        ("DELETE", "/v1/blocks/b1", None)]


def test_from_env_headers(monkeypatch):
    seen = {}
    monkeypatch.setattr(notes, "json_client", lambda base, headers, **kw: seen.update(base=base, headers=headers, **kw) or (lambda *a: {}))
    NotionNotes.from_env("tok")
    assert seen["headers"] == {"Authorization": "Bearer tok", "Notion-Version": "2022-06-28"}
    assert seen["base"] == "https://api.notion.com" and not seen.get("error_detail")
