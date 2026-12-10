from datetime import date
from io import BytesIO
from urllib.error import HTTPError

import pytest

from colf import http
from colf.chat import pillars
from colf.chat.pillars import PillarsChange, PillarsClient, apply, validate

T = date(2026, 12, 10)
D = date(2026, 12, 9)

SETTINGS = {
    "start_date": "2026-01-01",
    "words": [{"id": 1, "name": "Sereno", "archived": False}, {"id": 2, "name": "Vecchio", "archived": True}],
    "exercises": [{"id": 3, "name": "Squat", "archived": False}],
    "shakes": [{"id": 4, "name": "Beverone", "protein": 25, "archived": False}],
    "drinks": [{"id": 2, "name": "Birra", "ml": 330, "archived": False},
               {"id": 9, "name": "Vino", "ml": 150, "archived": True}],
}


def day_json(**over):
    d = {"date": D.isoformat(), "start_date": "2026-01-01", "sleep": "ok", "junk": 0, "mood": [], "exercises": [],
         "shakes": [{"id": 4, "name": "Beverone", "count": 0}],
         "drinks": [{"id": 2, "name": "Birra", "ml": 330, "count": 1}],
         "meals": [{"id": 5, "description": "pasta", "protein": 25, "veg": 1}],
         "activities": [{"id": 6, "kind": "corsa", "minutes": 30, "km": 5}]}
    d.update(over)
    return d


class FakeRequest:
    def __init__(self, day=None, fail_on=None):
        self.calls, self.day, self.fail_on = [], day or day_json(), fail_on

    def __call__(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if "2025-12-01" in path:
            raise RuntimeError("HTTP 422")
        if self.fail_on and self.fail_on in path:
            raise RuntimeError("HTTP 500")
        if path.startswith("/api/settings"):
            return SETTINGS
        return self.day


def make(**kw):
    fake = FakeRequest(**kw)
    return fake, PillarsClient(fake)


def test_from_env_sends_bearer(monkeypatch):
    seen = {}
    monkeypatch.setattr(pillars, "json_client", lambda base, headers, **kw: seen.update(base=base, headers=headers, **kw) or (lambda *a: {}))
    PillarsClient.from_env("http://x", "t")
    assert seen["headers"]["Authorization"] == "Bearer t" and seen["base"] == "http://x"
    assert seen["error_detail"] is True


def test_client_read_paths():
    fake, c = make()
    c.day(D, T); c.days(D, T, T); c.settings(T); c.summary("week", D, T); c.pillar("sonno", T)
    assert [x[1] for x in fake.calls] == [
        "/api/day/2026-12-09?today=2026-12-10",
        "/api/days?from=2026-12-09&to=2026-12-10&today=2026-12-10",
        "/api/settings?today=2026-12-10",
        "/api/summary?period=week&ref=2026-12-09&today=2026-12-10",
        "/api/pillars/sonno?today=2026-12-10"]


def test_validate_rejects_unknown_drink_and_future_day():
    _, c = make()
    entries, errors = validate([
        PillarsChange("drink", D, {"drink_id": 77, "count": 1}),
        PillarsChange("sleep", date(2026, 12, 11), {"value": "poco"}),
        PillarsChange("sleep", date(2025, 12, 1), {"value": "poco"}),
        PillarsChange("drink", D, {"drink_id": 9, "count": 2}),
        PillarsChange("mood", D, {"word_id": 2, "selected": True}),
        PillarsChange("exercise", D, {"exercise_id": 99, "done": True}),
        PillarsChange("shake", D, {"shake_id": 99, "count": 1}),
        PillarsChange("meal_delete", D, {"id": 55}),
        PillarsChange("activity_update", D, {"id": 55, "kind": "corsa"}),
    ], c, T)
    assert entries == [] and len(errors) == 9


def test_validate_count_label_shows_from_to():
    _, c = make()
    entries, errors = validate([PillarsChange("drink", D, {"drink_id": 2, "count": 3})], c, T)
    assert not errors
    assert entries[0]["before"] == 1 and "da 1 a 3" in entries[0]["label"]
    assert entries[0]["label"] == "🍺 Birra 330 ml: da 1 a 3"


def test_validate_labels():
    _, c = make()
    entries, _ = validate([
        PillarsChange("sleep", D, {"value": "poco"}),
        PillarsChange("meal_add", D, {"description": "pasta", "protein": 25, "veg": 1, "sources": []}),
        PillarsChange("meal_delete", D, {"id": 5}),
    ], c, T)
    assert entries[0]["label"] == "😴 Sonno: poco"
    assert entries[1]["label"] == "🍽️ Pasto: pasta · 25 g proteine · 1 verdura"
    assert entries[2]["label"].startswith("🗑️")


def test_apply_maps_each_kind_to_endpoint():
    fake, c = make()
    ch = [
        PillarsChange("sleep", D, {"value": "poco"}),
        PillarsChange("travel", D, {"in_viaggio": True}),
        PillarsChange("mood", D, {"word_id": 1, "selected": True}),
        PillarsChange("stimulated", D, {"value": True}),
        PillarsChange("exercise", D, {"exercise_id": 3, "done": True}),
        PillarsChange("meal_add", D, {"description": "x", "protein": 1, "veg": 0, "sources": []}),
        PillarsChange("meal_update", D, {"id": 5, "description": "x", "protein": 1, "veg": 0, "sources": []}),
        PillarsChange("meal_delete", D, {"id": 5}),
        PillarsChange("walk", D, {"value": True}),
        PillarsChange("activity_add", D, {"kind": "corsa", "intensity": "intensa", "minutes": 10, "km": 2.0}),
        PillarsChange("activity_update", D, {"id": 6, "kind": "corsa", "intensity": "intensa", "minutes": 10, "km": 2.0}),
        PillarsChange("activity_delete", D, {"id": 6}),
    ]
    entries, errors = validate(ch, c, T)
    assert not errors
    fake.calls.clear()
    res = apply(entries, c, T)
    assert all(ok for _, ok, _ in res)
    writes = [x for x in fake.calls if x[0] != "GET"]
    assert writes[0] == ("PUT", "/api/day/2026-12-09/sleep", {"value": "poco", "today": "2026-12-10"})
    assert writes[2] == ("PUT", "/api/day/2026-12-09/mood", {"word_id": 1, "selected": True, "today": "2026-12-10"})
    assert writes[5][:2] == ("POST", "/api/day/2026-12-09/meals")
    assert writes[6][:2] == ("PUT", "/api/day/2026-12-09/meals/5") and "id" not in writes[6][2]
    assert writes[7] == ("DELETE", "/api/day/2026-12-09/meals/5?today=2026-12-10", None)
    assert writes[9][:2] == ("POST", "/api/day/2026-12-09/activities")
    assert writes[10][:2] == ("PUT", "/api/day/2026-12-09/activities/6")
    assert writes[11] == ("DELETE", "/api/day/2026-12-09/activities/6?today=2026-12-10", None)


def test_apply_skips_changed_count_and_continues():
    fake, c = make()
    entries, _ = validate([PillarsChange("drink", D, {"drink_id": 2, "count": 3}),
                           PillarsChange("sleep", D, {"value": "poco"})], c, T)
    fake.day = day_json(drinks=[{"id": 2, "name": "Birra", "ml": 330, "count": 2}])
    res = apply(entries, c, T)
    assert res[0][1] is False and "cambiato nel frattempo" in res[0][2]
    assert res[1][1] is True
    assert not any("drink" in x[1] and x[0] == "PUT" for x in fake.calls)


def test_apply_http_error_on_one_entry_keeps_others():
    fake, c = make()
    entries, _ = validate([PillarsChange("sleep", D, {"value": "poco"}),
                           PillarsChange("walk", D, {"value": True})], c, T)
    fake.fail_on = "/sleep"
    res = apply(entries, c, T)
    assert res[0][1] is False and "HTTP 500" in res[0][2] and res[1][1] is True


def test_validate_pre_start_day_is_error_others_validate():
    _, c = make()
    entries, errors = validate([PillarsChange("sleep", date(2025, 12, 1), {"value": "poco"}),
                                PillarsChange("sleep", D, {"value": "poco"})], c, T)
    assert len(entries) == 1 and len(errors) == 1 and "prima dell'inizio" in errors[0]


def test_validate_day_fetch_failure_and_missing_field_are_errors():
    fake, c = make()
    entries, errors = validate([PillarsChange("sleep", D, {}),
                                PillarsChange("drink", D, {"drink_id": 2}),
                                PillarsChange("walk", D, {"value": True})], c, T)
    assert len(entries) == 1 and len(errors) == 2
    fake.fail_on = "/api/day/2026-12-09"
    entries, errors = validate([PillarsChange("walk", D, {"value": True})], c, T)
    assert entries == [] and "lettura" in errors[0]


def test_validate_coerces_integral_floats_and_rejects_fractions():
    fake, c = make()
    entries, errors = validate([
        PillarsChange("meal_add", D, {"description": "x", "protein": 30.0, "veg": 1.5, "sources": []}),
        PillarsChange("drink", D, {"drink_id": 2, "count": 3.0}),
        PillarsChange("activity_add", D, {"kind": "trekking", "intensity": "moderata", "minutes": 60.0, "km": 4.0,
                                          "elevation": 200.0}),
        PillarsChange("junk", D, {"count": 1.5}),
    ], c, T)
    assert len(errors) == 1 and "count deve essere un numero intero" in errors[0]
    fake.calls.clear()
    apply(entries, c, T)
    meal, drink, act = [x[2] for x in fake.calls if x[0] != "GET"]
    assert type(meal["protein"]) is int and meal["veg"] == 1.5 and type(drink["count"]) is int
    assert type(act["minutes"]) is int and type(act["elevation"]) is int and type(act["km"]) is float


@pytest.mark.parametrize("body,flag,expected", [
    (b'{"detail":[{"loc":["body","protein"],"msg":"Input should be a valid integer"}]}', True,
     "HTTP 422: http://x - protein: Input should be a valid integer"),
    (b'{"detail":"Non puoi segnare un giorno futuro"}', True, "HTTP 422: http://x - Non puoi segnare un giorno futuro"),
    (b'<html>', True, "HTTP 422: http://x"),
    (b'{"detail":"segreto"}', False, "HTTP 422: http://x"),
])
def test_http_error_detail_is_opt_in(monkeypatch, body, flag, expected):
    def fail(req, timeout):
        raise HTTPError(req.full_url, 422, "x", {}, BytesIO(body))
    monkeypatch.setattr(http, "urlopen", fail)
    with pytest.raises(RuntimeError) as exc:
        http.json_client("http://x", error_detail=flag)("PUT", "/p", {})
    assert str(exc.value) == expected


def test_apply_builds_the_inverse_of_each_write():
    fake, c = make(day=day_json(sleep="ok", walk=False, meals=[
        {"id": 5, "description": "pasta", "protein": 25, "veg": 1, "sources": []}]))
    entries, errors = validate([
        PillarsChange("sleep", D, {"value": "poco"}),
        PillarsChange("drink", D, {"drink_id": 2, "count": 3}),
        PillarsChange("meal_add", D, {"description": "x", "protein": 1, "veg": 0, "sources": []}),
        PillarsChange("meal_delete", D, {"id": 5}),
        PillarsChange("meal_update", D, {"id": 5, "description": "y", "protein": 2, "veg": 0, "sources": []}),
    ], c, T)
    assert not errors
    apply(entries, c, T)
    old = {"description": "pasta", "protein": 25, "veg": 1, "sources": []}
    assert [(e["undo"]["change"].kind, e["undo"]["change"].data) for e in entries] == [
        ("sleep", {"value": "ok"}),
        ("drink", {"drink_id": 2, "count": 1}),
        ("meal_delete", {"id": 5}),
        ("meal_add", old),
        ("meal_update", {**old, "id": 5}),
    ]
    assert entries[1]["undo"]["before"] == 3


def test_apply_failed_write_has_no_inverse():
    fake, c = make()
    entries, _ = validate([PillarsChange("sleep", D, {"value": "poco"})], c, T)
    fake.fail_on = "/sleep"
    apply(entries, c, T)
    assert "undo" not in entries[0]
