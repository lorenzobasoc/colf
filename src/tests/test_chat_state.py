import stat
from datetime import date, datetime, timezone

import pytest

from colf.chat.state import ChatState

UTC = timezone.utc


def test_default_tz_is_utc(tmp_path):
    assert ChatState(tmp_path / "state.json").tz.key == "UTC"


def test_tz_persists_across_instances(tmp_path):
    path = tmp_path / "state.json"
    ChatState(path).set_tz("Etc/GMT-5")
    assert ChatState(path).tz.key == "Etc/GMT-5"


def test_today_near_midnight_uses_saved_tz(tmp_path):
    state = ChatState(tmp_path / "state.json")
    state.set_tz("Etc/GMT-14")  # UTC+14: 23:30 UTC è già il giorno dopo
    assert state.today(datetime(2026, 12, 9, 23, 30, tzinfo=UTC)) == date(2026, 12, 10)


def test_set_tz_rejects_unknown_zone(tmp_path):
    with pytest.raises(ValueError):
        ChatState(tmp_path / "state.json").set_tz("Marte/Base")


def test_session_round_trip_and_provider_switch(tmp_path):
    path = tmp_path / "state.json"
    ChatState(path).set_session("claude", "sess-1")
    state = ChatState(path)
    assert state.session_for("claude") == "sess-1"
    assert state.session_for("other") is None


def test_reset_clears_session(tmp_path):
    state = ChatState(tmp_path / "state.json")
    state.set_session("claude", "sess-1")
    state.reset()
    assert state.session_for("claude") is None


def test_has_session(tmp_path):
    state = ChatState(tmp_path / "state.json")
    assert state.has_session() is False
    state.set_session("claude", "sess-1")
    assert state.has_session() is True
    state.reset()
    assert state.has_session() is False


def test_state_file_is_private(tmp_path):
    path = tmp_path / "state.json"
    ChatState(path).set_session("claude", "sess-1")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not list(tmp_path.glob("*.tmp"))


def test_empty_file_gives_defaults(tmp_path):
    path = tmp_path / "state.json"
    path.write_text("")
    state = ChatState(path)
    assert state.tz.key == "UTC"
    assert state.session_for("claude") is None


def test_invalid_json_gives_defaults_and_is_overwritten(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"tz": "Etc/GMT-5", "sess')
    state = ChatState(path)
    assert state.tz.key == "UTC"
    assert state.session_for("claude") is None
    state.set_session("claude", "sess-2")
    assert ChatState(path).session_for("claude") == "sess-2"  # file is valid again


def test_invalid_stored_tz_falls_back_to_default(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"tz": "Marte/Base"}')
    assert ChatState(path).tz.key == "UTC"


def test_session_without_provider_is_absent(tmp_path):
    path = tmp_path / "state.json"
    path.write_text('{"session": {"id": "sess-1"}}')
    assert ChatState(path).session_for("claude") is None
