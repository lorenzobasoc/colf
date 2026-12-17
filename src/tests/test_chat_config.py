from pathlib import Path

import pytest

from colf.chat import config, providers

ROOT = Path(__file__).resolve().parents[2]


def test_load_default_config():
    cfg = config.load(ROOT / "config" / "chat.toml")
    assert cfg.agent["provider"] == "claude-agent-sdk"
    assert cfg.agent["model"] == "claude-sonnet-5-5"
    assert cfg.router["provider"] == "none"


def test_load_uses_env_path(tmp_path, monkeypatch):
    p = tmp_path / "c.toml"
    p.write_text('[agent]\nprovider = "x"\n[router]\nprovider = "none"\n')
    monkeypatch.setenv("CHAT_CONFIG_PATH", str(p))
    assert config.load().agent["provider"] == "x"


def test_unknown_provider_lists_available(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[agent]\nprovider = "boh"\n[router]\nprovider = "none"\n')
    with pytest.raises(ValueError, match="claude-agent-sdk"):
        config.build_agent_provider(config.load(p))


def test_unknown_router_rejected(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[agent]\nprovider = "claude-agent-sdk"\n[router]\nprovider = "boh"\n')
    with pytest.raises(ValueError, match="none"):
        config.load(p)


def test_switch_provider_by_file_only(tmp_path, monkeypatch):
    class FakeProvider:
        name = "fake"

        def __init__(self, settings):
            self.settings = settings

        def delete_session(self, session_id):
            pass

    monkeypatch.setitem(providers.AGENTS, "fake", FakeProvider)
    p = tmp_path / "c.toml"
    p.write_text('[agent]\nprovider = "fake"\nmodel = "m"\n[router]\nprovider = "none"\n')
    built = config.build_agent_provider(config.load(p))
    assert isinstance(built, FakeProvider) and built.settings["model"] == "m"
    p.write_text('[agent]\nprovider = "claude-agent-sdk"\nmodel = "m"\n[router]\nprovider = "none"\n')
    assert type(config.build_agent_provider(config.load(p))).__name__ == "ClaudeSdkProvider"
