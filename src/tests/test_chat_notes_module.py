from colf.chat.modules.notes import NotesModule
from colf.chat.notes import MAX_TEXT, Block


class FakeNotes:
    def __init__(self, fail_on=None):
        self.log, self.fail_on = [], fail_on
        self.query = None

    title_fails = False

    def pages(self, query=""):
        if self.title_fails:
            raise RuntimeError("HTTP 429")
        self.query = query
        return [("p1", "Lista spesa")]

    def blocks(self, page_id):
        if page_id != "p1":
            raise RuntimeError("HTTP 404")
        return [Block("b1", "paragraph", "latte"), Block("b2", "table", None), Block("b3", "to_do", "pane")]

    def _do(self, *a):
        if a[1] == self.fail_on:
            raise RuntimeError("HTTP 500: x")
        self.log.append(a)

    def pages_fail(self): self.title_fails = True

    def add(self, page_id, text, after, block_type="paragraph"):
        self._do("add", page_id, text, after)
        return f"new{len(self.log)}"
    def edit(self, block_id, block_type, text): self._do("edit", block_id, block_type, text)
    def remove(self, block_id): self._do("remove", block_id)


def mod(**kw):
    return NotesModule(FakeNotes(**kw))


def test_prepare_valid():
    items, errors = mod().prepare([
        {"operazione": "aggiungi", "pagina": "p1", "testo": "uova"},
        {"operazione": "aggiungi", "pagina": "p1", "blocco": "b1", "testo": "burro"},
        {"operazione": "modifica", "pagina": "p1", "blocco": "b3", "testo": "pane integrale"},
        {"operazione": "elimina", "pagina": "p1", "blocco": "b1"}])
    assert errors == []
    assert [(i["op"], i["block"], i["type"]) for i in items] == [
        ("aggiungi", None, "paragraph"), ("aggiungi", "b1", "paragraph"), ("modifica", "b3", "to_do"), ("elimina", "b1", "paragraph")]
    assert items[0]["title"] == "Lista spesa"


def test_prepare_errors_keep_the_valid_ones():
    items, errors = mod().prepare([
        {"operazione": "aggiungi", "pagina": "zz", "testo": "x"},
        {"operazione": "modifica", "pagina": "p1", "blocco": "nope", "testo": "x"},
        {"operazione": "modifica", "pagina": "p1", "blocco": "b2", "testo": "x"},
        {"operazione": "elimina", "pagina": "p1", "blocco": "b2"},
        {"operazione": "aggiungi", "pagina": "p1"},
        {"operazione": "modifica", "pagina": "p1", "blocco": "b1"},
        {"operazione": "aggiungi", "pagina": "p1", "testo": "x" * (MAX_TEXT + 1)},
        {"operazione": "boh", "pagina": "p1"},
        {"operazione": "aggiungi", "pagina": "p1", "blocco": "nope", "testo": "x"},
        {"operazione": "aggiungi", "pagina": "p1", "testo": "ok"}])
    assert len(items) == 1 and items[0]["text"] == "ok"
    assert len(errors) == 9 and errors[0].startswith("nota 1:") and errors[8].startswith("nota 9:")


def test_write_isolates_failures_and_card_shows_them():
    m = mod(fail_on="b3")
    items, _ = m.prepare([{"operazione": "elimina", "pagina": "p1", "blocco": "b3"},
                          {"operazione": "modifica", "pagina": "p1", "blocco": "b1", "testo": "latte intero"}])
    results = m.write(items)
    assert [r[1] for r in results] == [False, True]
    assert m.notes.log == [("edit", "b1", "paragraph", "latte intero")]
    card = m.card(items, results, [])
    assert "Lista spesa" in card and "HTTP 500" in card


def test_no_rollback():
    m = mod()
    assert m.undo_items([{"op": "elimina"}]) == [] and m.retryable(RuntimeError()) is False
    assert "controlla" in m.hint(RuntimeError()).lower()


def test_tools():
    m = mod()
    tools = {t.name: t for t in m.tools()}
    assert tools["note_elenca"].fn({}) == {"note": [{"id": "p1", "titolo": "Lista spesa"}]}
    tools["note_cerca"].fn({"testo": "spesa"})
    assert m.notes.query == "spesa"
    assert tools["note_leggi"].fn({"pagina": "p1"})["righe"] == [
        "[b1] paragraph: latte", "[b2] table: (non modificabile)", "[b3] to_do: pane"]


def test_adds_after_same_block_keep_order():
    m = mod()
    items, _ = m.prepare([{"operazione": "aggiungi", "pagina": "p1", "blocco": "b1", "testo": "A"},
                          {"operazione": "aggiungi", "pagina": "p1", "blocco": "b1", "testo": "B"}])
    m.write(items)
    assert m.notes.log == [("add", "p1", "A", "b1"), ("add", "p1", "B", "new1")]


def test_prepare_rejects_use_of_a_block_deleted_earlier_in_the_batch():
    items, errors = mod().prepare([{"operazione": "elimina", "pagina": "p1", "blocco": "b1"},
                                   {"operazione": "modifica", "pagina": "p1", "blocco": "b1", "testo": "x"},
                                   {"operazione": "aggiungi", "pagina": "p1", "blocco": "b1", "testo": "x"}])
    assert len(items) == 1 and len(errors) == 2


def test_title_lookup_failure_falls_back_to_page_id():
    n = FakeNotes()
    n.pages_fail()
    items, errors = NotesModule(n).prepare([{"operazione": "aggiungi", "pagina": "p1", "testo": "x"}])
    assert errors == [] and items[0]["title"] == "p1"


def test_card_does_not_show_text_for_delete():
    m = mod()
    items, _ = m.prepare([{"operazione": "elimina", "pagina": "p1", "blocco": "b1", "testo": "zzz"}])
    assert "zzz" not in m.card(items, m.write(items), [])
