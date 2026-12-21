"""Synchronization of corpora from their sources, on demand or on a cron schedule."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from datetime import datetime

from croniter import croniter

from .config import Config, SourceConfig
from .embeddings import Embedder, EmbeddingError
from .sources import SourceError, make_source
from .store import Store

log = logging.getLogger(__name__)


@dataclass
class SyncResult:
    corpus: str
    status: str  # updated | unchanged | error
    revision: str | None = None
    documents: int = 0
    skipped: int = 0
    error: str | None = None


class Syncer:
    def __init__(self, cfg: Config, store: Store, embedder: Embedder | None = None, transports=None):
        self.cfg = cfg
        self.store = store
        self.embedder = embedder
        self._transports = transports or {}
        self._locks = {s.name: threading.Lock() for s in cfg.sources}

    def register_all(self) -> None:
        for src in self.cfg.sources:
            self.store.register(src.name, src.type, src.trust, src.description)
        gone = self.store.forget_others([s.name for s in self.cfg.sources])
        for name in gone:
            log.info("corpus %s removed: it is no longer in the configuration", name)

    def sync(self, src: SourceConfig, force: bool = False) -> SyncResult:
        with self._locks[src.name]:
            started = time.monotonic()
            source = make_source(self.cfg, src)
            if src.name in self._transports:
                source._transport = self._transports[src.name]
            try:
                revision, revision_date = source.head()
                current = self.store.corpus(src.name)
                if not force and current is not None and current["revision"] == revision and current["synced_at"]:
                    self.store.mark_checked(src.name)
                    result = SyncResult(src.name, "unchanged", revision, current["doc_count"])
                else:
                    snap = source.fetch(revision, revision_date)
                    self.store.replace_corpus(snap, src.type, src.trust)
                    result = SyncResult(src.name, "updated", revision, len(snap.documents), len(snap.skipped))
            except SourceError as exc:
                self.store.mark_error(src.name, str(exc))
                log.error("sync %s failed, previous index kept: %s", src.name, exc)
                return SyncResult(src.name, "error", error=str(exc))
            except Exception as exc:  # noqa: BLE001 - one bad source must not stop the others
                self.store.mark_error(src.name, f"{type(exc).__name__}: {exc}")
                log.exception("sync %s failed, previous index kept", src.name)
                return SyncResult(src.name, "error", error=f"{type(exc).__name__}: {exc}")
        if self.embedder is not None and result.status == "updated":
            try:
                count = self.embedder.index_missing(self.store)
                log.info("embedded %d documents", count)
            except EmbeddingError as exc:
                log.error("embedding after sync of %s failed, semantic search may miss documents: %s", src.name, exc)
        log.info(
            "sync %s: %s, revision %s, %d documents, %.1fs",
            src.name,
            result.status,
            (result.revision or "")[:12],
            result.documents,
            time.monotonic() - started,
        )
        return result

    def sync_all(self, force: bool = False, only: str | None = None) -> list[SyncResult]:
        sources = [self.cfg.source(only)] if only else self.cfg.sources
        return [self.sync(src, force=force) for src in sources]


class Scheduler(threading.Thread):
    """Runs an initial sync of every source, then each source on its cron schedule."""

    def __init__(self, syncer: Syncer, initial_sync: bool = True):
        super().__init__(name="docmcp-scheduler", daemon=True)
        self.syncer = syncer
        self.initial_sync = initial_sync
        self.initial_done = threading.Event()
        self._stop_event = threading.Event()

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        if self.initial_sync:
            self.syncer.sync_all()
        self.initial_done.set()
        schedules = {s.name: s.schedule for s in self.syncer.cfg.sources if s.schedule}
        if not schedules:
            return
        next_run = {name: _next(cron) for name, cron in schedules.items()}
        while not self._stop_event.is_set():
            name = min(next_run, key=lambda n: next_run[n])
            delay = (next_run[name] - datetime.now().astimezone()).total_seconds()
            if delay > 0 and self._stop_event.wait(delay):
                return
            self.syncer.sync(self.syncer.cfg.source(name))
            next_run[name] = _next(schedules[name])


def _next(cron: str) -> datetime:
    """Next run of a cron expression, on the wall clock: replicas fire at the same minute."""
    return croniter(cron, datetime.now().astimezone()).get_next(datetime)
