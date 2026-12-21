"""Command line: serve, sync, list, search, read, check-config."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import UTC, datetime

from .config import Config, ConfigError, load_config
from .embeddings import Embedder, EmbeddingError
from .search import Library, NotFound
from .store import Store
from .sync import Scheduler, Syncer

STANDARD_LOG_KEYS = set(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime", "color_message"}


class JsonFormatter(logging.Formatter):
    """One JSON object per line, ready for ELK."""

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        entry.update({k: v for k, v in vars(record).items() if k not in STANDARD_LOG_KEYS})
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=False, default=str)


def setup_logging(level: str, stream=sys.stderr) -> None:
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _components(cfg: Config) -> tuple[Store, Library, Syncer]:
    store = Store(cfg.db_path)
    embedder = Embedder(cfg) if cfg.embeddings.enabled else None
    library = Library(cfg, store, embedder)
    syncer = Syncer(cfg, store, embedder)
    syncer.register_all()
    return store, library, syncer


def _print(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="docmcp", description="Documentation corpora served to AI agents over MCP.")
    parser.add_argument("--config", help="configuration file (default: $DOCMCP_CONFIG, ./docmcp.yaml, /etc/docmcp)")
    sub = parser.add_subparsers(dest="command", required=True)

    serve = sub.add_parser("serve", help="run the MCP server")
    serve.add_argument("--transport", choices=["http", "stdio"], default="http")
    serve.add_argument("--no-initial-sync", action="store_true", help="serve the existing index without syncing first")

    sync = sub.add_parser("sync", help="synchronize corpora now")
    sync.add_argument("--source", help="only this source")
    sync.add_argument("--force", action="store_true", help="reindex even if the revision did not change")

    lst = sub.add_parser("list", help="list corpora, or the documents of a corpus")
    lst.add_argument("corpus", nargs="?")
    lst.add_argument("--theme", default="")

    srch = sub.add_parser("search", help="search the index")
    srch.add_argument("query")
    srch.add_argument("--corpus", action="append")
    srch.add_argument("--type")
    srch.add_argument("--limit", type=int)

    rd = sub.add_parser("read", help="print a document")
    rd.add_argument("corpus")
    rd.add_argument("path")

    sub.add_parser("check-config", help="validate the configuration and exit")

    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    setup_logging(cfg.log_level)

    if args.command == "check-config":
        print(f"ok: {len(cfg.sources)} sources: {', '.join(s.name for s in cfg.sources)}")
        return 0

    try:
        store, library, syncer = _components(cfg)
    except (ConfigError, EmbeddingError) as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2

    try:
        if args.command == "serve":
            return _serve(cfg, library, syncer, args)
        if args.command == "sync":
            results = syncer.sync_all(force=args.force, only=args.source)
            _print([r.__dict__ for r in results])
            return 1 if any(r.status == "error" for r in results) else 0
        if args.command == "list":
            _print(library.list_corpus(args.corpus, args.theme) if args.corpus else library.list_corpora())
            return 0
        if args.command == "search":
            _print(library.search(args.query, args.corpus, args.type, args.limit))
            return 0
        if args.command == "read":
            doc = library.read(args.corpus, args.path)
            print(doc.pop("content"))
            print(json.dumps(doc, ensure_ascii=False), file=sys.stderr)
            return 0
    except (NotFound, ValueError, ConfigError) as exc:
        print(str(exc), file=sys.stderr)
        return 1
    return 0


def _serve(cfg: Config, library: Library, syncer: Syncer, args) -> int:
    from .server import build_http_app, build_server

    scheduler = Scheduler(syncer, initial_sync=not args.no_initial_sync)

    def is_ready() -> bool:
        # Ready once every source had its first sync attempt and at least one corpus is indexed:
        # a starting pod never answers with a partial index.
        return scheduler.initial_done.is_set() and library.store.ready()

    mcp = build_server(cfg, library, is_ready)
    scheduler.start()
    if args.transport == "stdio":
        mcp.run(transport="stdio", show_banner=False)
        return 0
    import uvicorn

    app = build_http_app(cfg, mcp)
    uvicorn.run(
        app, host=cfg.listen.host, port=cfg.listen.port, log_config=None, proxy_headers=True, server_header=False
    )
    scheduler.stop()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
