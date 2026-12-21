"""A folder on the local disk: tests, stdio mode, or a checkout made by another job."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

from ..documents import RawFile, Snapshot, decode_text, is_markdown, select_prefix
from .base import Source, SourceError


class LocalSource(Source):
    @property
    def root(self) -> Path:
        return Path(self.src.path or "").expanduser()

    @property
    def location(self) -> str:
        return str(self.root)

    def _files(self) -> list[Path]:
        if not self.root.is_dir():
            raise SourceError(f"{self.src.name}: {self.root} is not a directory")
        return sorted(p for p in self.root.rglob("*") if p.is_file() and ".git" not in p.parts)

    def head(self) -> tuple[str, str | None]:
        digest = hashlib.sha256()
        latest = 0.0
        for file in self._files():
            rel = file.relative_to(self.root).as_posix()
            if not (is_markdown(rel) or rel in ("MANIFEST.md", "README.md")):
                continue
            digest.update(rel.encode())
            digest.update(file.read_bytes())
            latest = max(latest, file.stat().st_mtime)
        date = datetime.fromtimestamp(latest, UTC).isoformat() if latest else None
        return digest.hexdigest()[:40], date

    def fetch(self, revision: str, revision_date: str | None) -> Snapshot:
        files: list[RawFile] = []
        root_files: dict[str, str] = {}
        skipped: list[str] = []
        for file in self._files():
            rel = file.relative_to(self.root).as_posix()
            if rel in ("MANIFEST.md", "README.md"):
                root_files[rel] = decode_text(file.read_bytes())[0]
            if not is_markdown(rel) or select_prefix(rel, self.src.paths) is None:
                continue
            if file.stat().st_size > self.cfg.max_file_bytes:
                skipped.append(f"{rel}: larger than {self.cfg.max_file_bytes} bytes")
                continue
            text, valid = decode_text(file.read_bytes())
            if not valid:
                skipped.append(f"{rel}: not valid UTF-8, indexed with replacement characters")
            files.append(RawFile(path=rel, text=text, url=None))
        snap = self.snapshot_from_files(files, revision, revision_date, root_files)
        snap.skipped.extend(skipped)
        return snap
