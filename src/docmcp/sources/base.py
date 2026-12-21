"""Common source behaviour: HTTP client, archive reading, snapshot building."""

from __future__ import annotations

import io
import logging
import zipfile
from collections.abc import Callable, Iterable

import httpx

from ..config import Config, SourceConfig
from ..documents import (
    RawFile,
    Snapshot,
    build_document,
    decode_text,
    is_excluded,
    is_markdown,
    manifest_subject,
    readme_summary,
    safe_path,
    select_prefix,
    theme_of,
)

log = logging.getLogger(__name__)

USER_AGENT = "docmcp"


class SourceError(RuntimeError):
    """A source could not be fetched. The previous index stays served."""


class Source:
    """A corpus provider. Subclasses implement `head` and `fetch`."""

    def __init__(self, cfg: Config, src: SourceConfig, transport: httpx.BaseTransport | None = None):
        self.cfg = cfg
        self.src = src
        self._transport = transport

    # -- to implement -----------------------------------------------------
    def head(self) -> tuple[str, str | None]:
        """Return (revision id, revision date) without downloading content."""
        raise NotImplementedError

    def fetch(self, revision: str, revision_date: str | None) -> Snapshot:
        raise NotImplementedError

    @property
    def location(self) -> str:
        raise NotImplementedError

    # -- helpers ----------------------------------------------------------
    def client(self, timeout: float = 60.0) -> httpx.Client:
        mounts = None
        if self._transport is None and self.src.proxy and (self.cfg.proxy.http or self.cfg.proxy.https):
            verify = self.cfg.ssl_context(self.src)
            mounts = {}
            if self.cfg.proxy.http:
                mounts["http://"] = httpx.HTTPTransport(proxy=self.cfg.proxy.http, verify=verify)
            if self.cfg.proxy.https:
                mounts["https://"] = httpx.HTTPTransport(proxy=self.cfg.proxy.https, verify=verify)
        headers = {"User-Agent": USER_AGENT, **self.src.auth.headers()}
        return httpx.Client(
            headers=headers,
            timeout=timeout,
            follow_redirects=True,
            trust_env=False,
            verify=self.cfg.ssl_context(self.src),
            transport=self._transport,
            mounts=mounts,
        )

    def get(self, client: httpx.Client, url: str, **kwargs) -> httpx.Response:
        try:
            resp = client.get(url, **kwargs)
        except httpx.HTTPError as exc:
            raise SourceError(f"{self.src.name}: request to {_strip_query(url)} failed: {exc}") from exc
        if resp.status_code >= 400:
            raise SourceError(f"{self.src.name}: {_strip_query(url)} answered HTTP {resp.status_code}")
        return resp

    def snapshot_from_files(
        self,
        files: Iterable[RawFile],
        revision: str,
        revision_date: str | None,
        root_files: dict[str, str] | None = None,
    ) -> Snapshot:
        """Select, parse and wrap files that match the configured paths."""
        root_files = root_files or {}
        description = self.src.description
        if not description and "MANIFEST.md" in root_files:
            description = manifest_subject(root_files["MANIFEST.md"])
        if not description and "README.md" in root_files:
            description = readme_summary(root_files["README.md"])
        snap = Snapshot(
            corpus=self.src.name,
            commit=revision,
            commit_date=revision_date,
            location=self.location,
            description=description,
        )
        for raw in files:
            prefix = select_prefix(raw.path, self.src.paths)
            if prefix is None or not is_markdown(raw.path) or is_excluded(raw.path, self.src.exclude):
                continue
            snap.documents.append(build_document(self.src.name, raw, theme_of(raw.path, prefix), self.src.trust))
        snap.documents.sort(key=lambda d: d.path)
        return snap

    def snapshot_from_zip(
        self,
        data: bytes,
        revision: str,
        revision_date: str | None,
        url_for: Callable[[str], str | None],
        strip_top_dir: bool = False,
    ) -> Snapshot:
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise SourceError(f"{self.src.name}: the archive is not a valid zip file") from exc
        files: list[RawFile] = []
        root_files: dict[str, str] = {}
        skipped: list[str] = []
        with archive:
            for info in archive.infolist():
                if info.is_dir():
                    continue
                name = info.filename
                if strip_top_dir:
                    name = name.split("/", 1)[1] if "/" in name else ""
                path = safe_path(name) if name else None
                if not path:
                    continue
                if path in ("MANIFEST.md", "README.md"):
                    root_files[path] = decode_text(archive.read(info))[0]
                if not is_markdown(path) or select_prefix(path, self.src.paths) is None:
                    continue
                if info.file_size > self.cfg.max_file_bytes:
                    skipped.append(f"{path}: larger than {self.cfg.max_file_bytes} bytes")
                    continue
                text, valid = decode_text(archive.read(info))
                if not valid:
                    skipped.append(f"{path}: not valid UTF-8, indexed with replacement characters")
                files.append(RawFile(path=path, text=text, url=url_for(path)))
        snap = self.snapshot_from_files(files, revision, revision_date, root_files)
        snap.skipped.extend(skipped)
        for line in skipped:
            log.warning("%s: %s", self.src.name, line)
        return snap


def _strip_query(url: str) -> str:
    return url.split("?", 1)[0]
