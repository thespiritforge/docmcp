import pytest

from docmcp.config import ConfigError, config_from_dict


def test_unknown_key_rejected():
    with pytest.raises(ConfigError, match="colour"):
        config_from_dict({"sources": [{"name": "a", "type": "local", "path": "/x", "colour": "red"}]})


def test_required_fields_and_cron():
    with pytest.raises(ConfigError, match="needs"):
        config_from_dict({"sources": [{"name": "a", "type": "azure-devops"}]})
    with pytest.raises(ConfigError, match="cron"):
        config_from_dict({"sources": [{"name": "a", "type": "local", "path": "/x", "schedule": "every hour"}]})


def test_duplicates_and_names():
    with pytest.raises(ConfigError, match="duplicate"):
        config_from_dict({"sources": [{"name": "a", "type": "local", "path": "/x"}] * 2})
    with pytest.raises(ConfigError, match="name"):
        config_from_dict({"sources": [{"name": "Bad Name", "type": "local", "path": "/x"}]})


def test_auth_token_env_must_be_set(monkeypatch):
    monkeypatch.delenv("NOPE_TOKEN", raising=False)
    with pytest.raises(ConfigError, match="NOPE_TOKEN"):
        config_from_dict({"auth_token_env": "NOPE_TOKEN"})


def test_defaults():
    cfg = config_from_dict(
        {
            "listen": {"port": 9000},
            "sources": [
                {"name": "doc", "type": "github", "slug": "o/r", "paths": ["/doc"]},
                {"name": "wiki", "type": "confluence", "base_url": "https://w/", "space": "S", "page_id": "1"},
            ],
        }
    )
    assert cfg.listen.port == 9000
    assert cfg.sources[0].paths == ["doc/"] and cfg.sources[0].trust == "curated"
    assert cfg.sources[1].trust == "converted" and cfg.sources[1].paths == [""]
    assert cfg.sources[1].base_url == "https://w"
