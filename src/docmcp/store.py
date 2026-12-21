"""SQLite storage: corpora, documents, a full-text index and optional embeddings.

One sync replaces a corpus in a single transaction, so readers see either the
old corpus or the new one, never a mix. A failed sync leaves the old corpus
in place and records the error.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .documents import Snapshot

SCHEMA = """
CREATE TABLE IF NOT EXISTS corpora (
    name          TEXT PRIMARY KEY,
    source_type   TEXT NOT NULL,
    trust         TEXT NOT NULL,
    description   TEXT,
    location      TEXT,
    revision      TEXT,
    revision_date TEXT,
    synced_at     TEXT,
    doc_count     INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'pending',
    error         TEXT,
    checked_at    TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id             INTEGER PRIMARY KEY,
    corpus         TEXT NOT NULL,
    path           TEXT NOT NULL,
    theme          TEXT NOT NULL,
    title          TEXT NOT NULL,
    owns           TEXT NOT NULL,
    open_when      TEXT NOT NULL,
    doc_type       TEXT NOT NULL,
    body           TEXT NOT NULL,
    size_chars     INTEGER NOT NULL,
    trust          TEXT NOT NULL,
    frontmatter_ok INTEGER NOT NULL,
    url            TEXT,
    content_hash   TEXT NOT NULL,
    UNIQUE (corpus, path)
);
CREATE INDEX IF NOT EXISTS documents_corpus ON documents (corpus, theme, path);
CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
    doc_id UNINDEXED,
    corpus UNINDEXED,
    title,
    owns,
    open_when,
    body,
    tokenize = 'unicode61 remove_diacritics 2'
);
CREATE TABLE IF NOT EXISTS embeddings (
    content_hash TEXT NOT NULL,
    model        TEXT NOT NULL,
    dim          INTEGER NOT NULL,
    vector       BLOB NOT NULL,
    PRIMARY KEY (content_hash, model)
);
"""

DOC_COLUMNS = (
    "id, corpus, path, theme, title, owns, open_when, doc_type, size_chars, trust, frontmatter_ok, url, content_hash"
)


def now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat()


class Store:
    """Thread-safe access to the database. Each call uses its own connection."""

    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._write_lock = threading.Lock()
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(SCHEMA)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    # -- writes -------------------------------------------------------------
    def register(self, name: str, source_type: str, trust: str, description: str | None) -> None:
        """Make a configured corpus visible before its first sync."""
        with self._write_lock, self.connect() as conn:
            conn.execute(
                """INSERT INTO corpora (name, source_type, trust, description)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(name) DO UPDATE SET source_type = excluded.source_type,
                       trust = excluded.trust,
                       description = COALESCE(excluded.description, corpora.description)""",
                (name, source_type, trust, description),
            )

    def forget_others(self, keep: list[str]) -> list[str]:
        """Remove corpora that are no longer configured (the whitelist shrank)."""
        with self._write_lock, self.connect() as conn:
            rows = conn.execute("SELECT name FROM corpora").fetchall()
            gone = [r["name"] for r in rows if r["name"] not in keep]
            for name in gone:
                self._delete_corpus(conn, name)
                conn.execute("DELETE FROM corpora WHERE name = ?", (name,))
        return gone

    @staticmethod
    def _delete_corpus(conn: sqlite3.Connection, name: str) -> None:
        conn.execute("DELETE FROM documents_fts WHERE corpus = ?", (name,))
        conn.execute("DELETE FROM documents WHERE corpus = ?", (name,))

    def replace_corpus(self, snap: Snapshot, source_type: str, trust: str) -> None:
        with self._write_lock, self.connect() as conn:
            self._delete_corpus(conn, snap.corpus)
            for doc in snap.documents:
                cur = conn.execute(
                    """INSERT INTO documents (corpus, path, theme, title, owns, open_when, doc_type, body,
                           size_chars, trust, frontmatter_ok, url, content_hash)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        doc.corpus,
                        doc.path,
                        doc.theme,
                        doc.title,
                        doc.owns,
                        doc.open_when,
                        doc.doc_type,
                        doc.body,
                        doc.size_chars,
                        doc.trust,
                        int(doc.frontmatter_ok),
                        doc.url,
                        doc.content_hash,
                    ),
                )
                conn.execute(
                    "INSERT INTO documents_fts (doc_id, corpus, title, owns, open_when, body) VALUES (?, ?, ?, ?, ?, ?)",
                    (cur.lastrowid, doc.corpus, doc.title, doc.owns, doc.open_when, doc.body),
                )
            stamp = now_iso()
            conn.execute(
                """INSERT INTO corpora (name, source_type, trust, description, location, revision, revision_date,
                       synced_at, doc_count, status, error, checked_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ok', NULL, ?)
                   ON CONFLICT(name) DO UPDATE SET source_type = excluded.source_type, trust = excluded.trust,
                       description = excluded.description, location = excluded.location,
                       revision = excluded.revision, revision_date = excluded.revision_date,
                       synced_at = excluded.synced_at, doc_count = excluded.doc_count,
                       status = 'ok', error = NULL, checked_at = excluded.checked_at""",
                (
                    snap.corpus,
                    source_type,
                    trust,
                    snap.description,
                    snap.location,
                    snap.commit,
                    snap.commit_date,
                    stamp,
                    len(snap.documents),
                    stamp,
                ),
            )

    def mark_checked(self, name: str) -> None:
        with self._write_lock, self.connect() as conn:
            conn.execute(
                "UPDATE corpora SET checked_at = ?, status = 'ok', error = NULL WHERE name = ?", (now_iso(), name)
            )

    def mark_error(self, name: str, error: str) -> None:
        with self._write_lock, self.connect() as conn:
            conn.execute(
                "UPDATE corpora SET checked_at = ?, status = 'error', error = ? WHERE name = ?",
                (now_iso(), error[:1000], name),
            )

    def save_embeddings(self, model: str, items: list[tuple[str, bytes, int]]) -> None:
        with self._write_lock, self.connect() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO embeddings (content_hash, model, dim, vector) VALUES (?, ?, ?, ?)",
                [(h, model, dim, vec) for h, vec, dim in items],
            )

    def prune_embeddings(self, model: str) -> None:
        with self._write_lock, self.connect() as conn:
            conn.execute(
                "DELETE FROM embeddings WHERE model = ? AND content_hash NOT IN (SELECT content_hash FROM documents)",
                (model,),
            )

    # -- reads --------------------------------------------------------------
    def corpus(self, name: str) -> sqlite3.Row | None:
        with self.connect() as conn:
            return conn.execute("SELECT * FROM corpora WHERE name = ?", (name,)).fetchone()

    def corpora(self) -> list[sqlite3.Row]:
        with self.connect() as conn:
            return conn.execute("SELECT * FROM corpora ORDER BY name").fetchall()

    def ready(self) -> bool:
        try:
            with self.connect() as conn:
                return conn.execute("SELECT 1 FROM corpora WHERE synced_at IS NOT NULL LIMIT 1").fetchone() is not None
        except sqlite3.Error:
            return False

    def documents(self, corpus: str, theme_prefix: str = "") -> list[sqlite3.Row]:
        theme_prefix = theme_prefix.strip("/")
        with self.connect() as conn:
            if theme_prefix:
                return conn.execute(
                    f"SELECT {DOC_COLUMNS} FROM documents WHERE corpus = ? AND (theme = ? OR theme LIKE ? ESCAPE '\\')"
                    " ORDER BY theme, path",
                    (corpus, theme_prefix, _escape_like(theme_prefix) + "/%"),
                ).fetchall()
            return conn.execute(
                f"SELECT {DOC_COLUMNS} FROM documents WHERE corpus = ? ORDER BY theme, path", (corpus,)
            ).fetchall()

    def document(self, corpus: str, path: str) -> sqlite3.Row | None:
        with self.connect() as conn:
            return conn.execute(
                f"SELECT {DOC_COLUMNS}, body FROM documents WHERE corpus = ? AND path = ?", (corpus, path)
            ).fetchone()

    def paths(self, corpus: str | None = None) -> list[tuple[str, str]]:
        with self.connect() as conn:
            if corpus:
                rows = conn.execute("SELECT corpus, path FROM documents WHERE corpus = ?", (corpus,)).fetchall()
            else:
                rows = conn.execute("SELECT corpus, path FROM documents").fetchall()
        return [(r["corpus"], r["path"]) for r in rows]

    def documents_by_ids(self, ids: list[int]) -> dict[int, sqlite3.Row]:
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        with self.connect() as conn:
            rows = conn.execute(
                f"SELECT {DOC_COLUMNS}, substr(body, 1, 600) AS head FROM documents WHERE id IN ({marks})", ids
            ).fetchall()
        return {r["id"]: r for r in rows}

    def lexical(
        self,
        fts_query: str,
        corpora: list[str] | None,
        doc_type: str | None,
        limit: int,
        snippet_tokens: int,
    ) -> list[sqlite3.Row]:
        where = ["documents_fts MATCH ?"]
        params: list[object] = [fts_query]
        if corpora:
            where.append(f"documents_fts.corpus IN ({','.join('?' * len(corpora))})")
            params.extend(corpora)
        if doc_type:
            where.append("d.doc_type = ?")
            params.append(doc_type)
        sql = f"""
            SELECT d.id, d.corpus, d.path, d.theme, d.title, d.owns, d.open_when, d.doc_type, d.size_chars,
                   d.trust, d.frontmatter_ok, d.url,
                   bm25(documents_fts, 0.0, 0.0, 3.0, 5.0, 4.0, 1.0) AS score,
                   snippet(documents_fts, 5, '**', '**', '…', ?) AS snippet
            FROM documents_fts JOIN documents d ON d.id = documents_fts.doc_id
            WHERE {" AND ".join(where)}
            ORDER BY score
            LIMIT ?"""
        with self.connect() as conn:
            return conn.execute(sql, [snippet_tokens, *params, limit]).fetchall()

    def vectors(self, model: str, corpora: list[str] | None, doc_type: str | None) -> list[sqlite3.Row]:
        where = ["e.model = ?"]
        params: list[object] = [model]
        if corpora:
            where.append(f"d.corpus IN ({','.join('?' * len(corpora))})")
            params.extend(corpora)
        if doc_type:
            where.append("d.doc_type = ?")
            params.append(doc_type)
        sql = f"""SELECT d.id, e.dim, e.vector FROM documents d
                  JOIN embeddings e ON e.content_hash = d.content_hash
                  WHERE {" AND ".join(where)}"""
        with self.connect() as conn:
            return conn.execute(sql, params).fetchall()

    def missing_embeddings(self, model: str) -> list[sqlite3.Row]:
        with self.connect() as conn:
            return conn.execute(
                """SELECT DISTINCT d.content_hash, d.title, d.owns, d.open_when, d.body FROM documents d
                   LEFT JOIN embeddings e ON e.content_hash = d.content_hash AND e.model = ?
                   WHERE e.content_hash IS NULL""",
                (model,),
            ).fetchall()


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
