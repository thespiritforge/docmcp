from __future__ import annotations

import io
import zipfile
from pathlib import Path

import pytest

from docmcp.config import config_from_dict
from docmcp.search import Library
from docmcp.store import Store
from docmcp.sync import Syncer

MANIFEST = """# Manifest

This file defines the scope of this repository.

## Subject

The AI platform: gateway, models and how teams use them.

## Included

- Gateway usage
"""

DOCS = {
    "doc/index.md": """---
owns: the entry point of the documentation and the list of its themes.
open-when: looking for a document without knowing its theme.
---

# Documentation

- [Gateway](gateway/index.md)
""",
    "doc/gateway/index.md": """---
owns: the gateway theme and the list of its documents.
open-when: looking for a document about the AI gateway.
---

# Gateway

- [Request a key](request-key.md)
""",
    "doc/gateway/request-key.md": """---
owns: how a team requests a virtual key for its use case.
open-when: before calling a model for a new use case.
---

# Request a key

Open a ticket in the AI-RUN queue with the use case number. The platform team creates the key.
""",
    "doc/gateway/deploiement.md": """---
owns: le déploiement d'un modèle sur la plateforme.
open-when: avant de demander la mise en production d'un modèle.
---

# Déploiement d'un modèle

La qualification précède toute mise en production.
""",
    "doc/README.md": "# Generated index\n\nrequest-key deploiement\n",
    "tmp/notes.md": "# scratch\n\nsecret notes about keys\n",
    "README.md": "# Documentation\n\nStart reading at doc/index.md.\n",
    "MANIFEST.md": MANIFEST,
}


def write_tree(root: Path, files: dict[str, str]) -> Path:
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def make_zip(files: dict[str, str], top: str = "") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        for rel, text in files.items():
            archive.writestr(f"{top}{rel}", text)
    return buf.getvalue()


@pytest.fixture
def corpus_dir(tmp_path: Path) -> Path:
    return write_tree(tmp_path / "platform_doc", DOCS)


@pytest.fixture
def legacy_dir(tmp_path: Path) -> Path:
    return write_tree(
        tmp_path / "legacy",
        {
            "guide/logging.md": "# Logging guide\n\nUse the bank logger for every application log.\n",
            "README.md": "# Python community\n\nShared Python practices of the bank.\n",
        },
    )


@pytest.fixture
def cfg(tmp_path: Path, corpus_dir: Path, legacy_dir: Path):
    return config_from_dict(
        {
            "data_dir": str(tmp_path / "data"),
            "sources": [
                {"name": "platform-doc", "type": "local", "path": str(corpus_dir)},
                {"name": "python-guide", "type": "local", "path": str(legacy_dir), "paths": ["/"], "exclude": []},
            ],
        }
    )


@pytest.fixture
def synced(cfg):
    store = Store(cfg.db_path)
    syncer = Syncer(cfg, store)
    syncer.register_all()
    results = syncer.sync_all()
    assert all(r.status == "updated" for r in results), results
    return cfg, store, Library(cfg, store), syncer
