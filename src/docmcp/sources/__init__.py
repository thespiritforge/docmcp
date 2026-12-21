"""Source providers: where a corpus comes from."""

from __future__ import annotations

from ..config import Config, SourceConfig
from .base import Source, SourceError


def make_source(cfg: Config, src: SourceConfig) -> Source:
    if src.type == "azure-devops":
        from .azuredevops import AzureDevOpsSource

        return AzureDevOpsSource(cfg, src)
    if src.type == "github":
        from .github import GitHubSource

        return GitHubSource(cfg, src)
    if src.type == "confluence":
        from .confluence import ConfluenceSource

        return ConfluenceSource(cfg, src)
    if src.type == "local":
        from .local import LocalSource

        return LocalSource(cfg, src)
    raise SourceError(f"unknown source type {src.type!r}")


__all__ = ["Source", "SourceError", "make_source"]
