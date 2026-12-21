import json
import logging

import pytest
import yaml

from docmcp.cli import JsonFormatter, main


@pytest.fixture
def config_file(tmp_path, corpus_dir):
    file = tmp_path / "docmcp.yaml"
    file.write_text(
        yaml.safe_dump(
            {
                "data_dir": str(tmp_path / "data"),
                "sources": [{"name": "platform-doc", "type": "local", "path": str(corpus_dir)}],
            }
        ),
        encoding="utf-8",
    )
    return str(file)


def test_check_config(config_file, capsys):
    assert main(["--config", config_file, "check-config"]) == 0
    assert "platform-doc" in capsys.readouterr().out


def test_invalid_config_exits_2(tmp_path, capsys):
    file = tmp_path / "bad.yaml"
    file.write_text("sources: [{name: a, type: ftp}]", encoding="utf-8")
    assert main(["--config", str(file), "check-config"]) == 2
    assert "sources.0.type" in capsys.readouterr().err


def test_missing_config_exits_2(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DOCMCP_CONFIG", raising=False)
    assert main(["check-config"]) == 2
    assert "no configuration file" in capsys.readouterr().err


def test_sync_search_list_read(config_file, capsys):
    assert main(["--config", config_file, "sync"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["status"] == "updated"

    assert main(["--config", config_file, "search", "virtual key", "--limit", "1"]) == 0
    found = json.loads(capsys.readouterr().out)
    assert found["results"][0]["path"] == "doc/gateway/request-key.md"

    assert main(["--config", config_file, "list"]) == 0
    assert json.loads(capsys.readouterr().out)["corpora"][0]["documents"] == 4

    assert main(["--config", config_file, "read", "platform-doc", "doc/gateway/request-key.md"]) == 0
    assert capsys.readouterr().out.startswith("# Request a key")

    assert main(["--config", config_file, "read", "platform-doc", "nope.md"]) == 1


def test_sync_error_exits_1(tmp_path, capsys):
    file = tmp_path / "docmcp.yaml"
    file.write_text(
        yaml.safe_dump(
            {
                "data_dir": str(tmp_path / "data"),
                "sources": [{"name": "gone", "type": "local", "path": str(tmp_path / "missing")}],
            }
        ),
        encoding="utf-8",
    )
    assert main(["--config", str(file), "sync"]) == 1
    assert json.loads(capsys.readouterr().out)[0]["status"] == "error"


def test_json_log_line_carries_extra_fields():
    record = logging.LogRecord("docmcp.calls", logging.INFO, __file__, 1, "tool call", (), None)
    record.tool = "search"
    record.duration_ms = 1.5
    entry = json.loads(JsonFormatter().format(record))
    assert entry["message"] == "tool call" and entry["tool"] == "search" and entry["duration_ms"] == 1.5
    assert entry["level"] == "INFO" and "time" in entry
