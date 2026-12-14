from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from paper_trail import Memory

from colf.chat.modules.memory import MemoryModule

NOW = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)


@pytest.fixture
def env(tmp_path):
    memory = Memory(tmp_path / "m.sqlite", lambda: NOW)
    memory.message("user", "non mi piace il pesce")
    resets, forgotten = [], []
    module = MemoryModule(memory, fresh=lambda: False, forget_session=forgotten.append,
                          reset=lambda: resets.append(True))
    return SimpleNamespace(memory=memory, module=module, resets=resets, forgotten=forgotten)


def written(env, raw):
    items, errors = env.module.prepare([raw])
    assert not errors
    results = env.module.write(items)
    return items, env.module.card(items, results, errors)


def test_remember_and_rollback(env):
    items, card = written(env, {"azione": "ricorda", "tipo": "preferenza", "testo": "niente pesce"})
    assert "Ricorderò: niente pesce" in card
    env.module.rollback(env.module.undo_items(items))
    assert env.memory.memories() == []


def test_replacing_uses_the_path(env):
    written(env, {"azione": "ricorda", "tipo": "decisione", "testo": "palestra il lunedì"})
    path = env.memory.search("palestra", where="ricordi")[0]["percorso"]
    written(env, {"azione": "ricorda", "tipo": "decisione", "testo": "palestra il giovedì", "sostituisce": path})
    assert [m["text"] for m in env.memory.memories()] == ["palestra il giovedì"]


def test_forget_then_expire_purges(env):
    written(env, {"azione": "ricorda", "tipo": "fatto", "testo": "studia l'ornitorinco"})
    env.memory.add_sdk_session("s-1")
    path = env.memory.search("ornitorinco", where="ricordi")[0]["percorso"]
    items, card = written(env, {"azione": "dimentica", "percorsi": [path]})
    assert "Dimentico: fatto: studia l'ornitorinco" in card and "Telegram" in card
    assert env.memory.memories() == []
    env.module.expired(env.module.undo_items(items))
    assert env.resets and env.forgotten == ["s-1"] and env.memory.search("ornitorinco") == []


def test_forget_then_rollback_keeps_everything(env):
    written(env, {"azione": "ricorda", "tipo": "fatto", "testo": "ha un gatto"})
    path = env.memory.search("gatto", where="ricordi")[0]["percorso"]
    items, _ = written(env, {"azione": "dimentica", "percorsi": [path]})
    env.module.rollback(env.module.undo_items(items))
    assert len(env.memory.memories()) == 1


@pytest.mark.parametrize("raw", [{"azione": "boh"}, {"azione": "ricorda"}, {"azione": "dimentica", "percorsi": ["x"]},
                                 {"azione": "dimentica"}, "testo"])
def test_bad_entries_become_errors(env, raw):
    items, errors = env.module.prepare([raw])
    assert items == [] and errors


def test_read_tools(env):
    tools = {t.name: t.fn for t in env.module.tools()}
    assert set(tools) == {"memoria_elenca", "memoria_leggi", "memoria_cerca"}
    hit = tools["memoria_cerca"]({"testo": "pesce"})["risultati"][0]
    assert "pesce" in tools["memoria_leggi"]({"percorso": hit["percorso"]})["testo"]
    assert tools["memoria_elenca"]({})["voci"]


def test_a_whole_conversation_is_forgotten_only_on_explicit_request(env):
    env.memory.close_current()
    env.memory.message("user", "parliamo di ornitorinco e di palestra")
    path = env.memory.search("palestra", where="messaggi")[0]["percorso"].rsplit("/", 2)[0]
    for whole in (path, path + "/messaggi"):
        items, errors = env.module.prepare([{"azione": "dimentica", "percorsi": [whole]}])
        assert items == [] and "conversazione_intera" in errors[0]
    items, card = written(env, {"azione": "dimentica", "percorsi": [path], "conversazione_intera": True})
    assert "Dimentico tutta la conversazione" in card and env.memory.search("ornitorinco") == []


def test_forgetting_restarts_the_model_conversation_at_once(env):
    written(env, {"azione": "ricorda", "tipo": "fatto", "testo": "ha un gatto"})
    assert env.resets == []
    path = env.memory.search("gatto", where="ricordi")[0]["percorso"]
    written(env, {"azione": "dimentica", "percorsi": [path]})
    assert env.resets == [True]


def test_a_two_turn_request_leaves_the_diary_clean(env):
    written(env, {"azione": "ricorda", "tipo": "preferenza", "testo": "niente pesce"})
    env.memory.close_current()
    env.memory.message("user", "dimentica la cosa del pesce")
    env.memory.lookup("memoria_cerca", {})
    env.memory.message("assistant", "Intendi 'niente pesce'?")
    env.memory.message("user", "sì")
    path = env.memory.search("pesce", where="ricordi")[0]["percorso"]
    items, _ = written(env, {"azione": "dimentica", "percorsi": [path]})
    env.module.expired(env.module.undo_items(items))
    assert env.memory.search("pesce") == []


def test_a_month_summary_cannot_be_forgotten_alone(env):
    with env.memory.tx() as db:
        db.execute("INSERT INTO cards(type, period, title, text) VALUES('month', '2026-11', 'Novembre', 'x')")
    items, errors = env.module.prepare([{"azione": "dimentica", "percorsi": ["colf://memoria/mesi/2026-11"]}])
    assert items == [] and "mese" in errors[0]


def test_search_says_when_there_is_more(env):
    for i in range(14):
        env.memory.message("user", f"pesce {i}")
    search = {t.name: t.fn for t in env.module.tools()}["memoria_cerca"]
    first = search({"testo": "pesce"})
    second = search({"testo": "pesce", "da": 10})
    assert first["altri"] is True and second["altri"] is False
    assert len(first["risultati"]) == 10 and len(second["risultati"]) == 5
