"""Azure DevOps Services and Azure DevOps Server (TFS) Git repositories."""

from __future__ import annotations

from urllib.parse import quote

from ..documents import Snapshot
from .base import Source, SourceError


class AzureDevOpsSource(Source):
    """Downloads the repository at one commit as a zip archive.

    `base_url` is the organization or collection URL, for example
    `https://dev.azure.com/myorg` or `https://tfs.example.lu/tfs/DefaultCollection`.
    """

    @property
    def _branch(self) -> str:
        ref = self.src.ref
        return ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ref

    @property
    def _repo_api(self) -> str:
        s = self.src
        return f"{s.base_url}/{quote(s.project or '', safe='')}/_apis/git/repositories/{quote(s.repo or '', safe='')}"

    @property
    def location(self) -> str:
        s = self.src
        return f"{s.base_url}/{s.project}/_git/{s.repo}@{self._branch}"

    def head(self) -> tuple[str, str | None]:
        params = {
            "searchCriteria.itemVersion.version": self._branch,
            "searchCriteria.$top": "1",
            "api-version": self.src.api_version,
        }
        with self.client() as client:
            data = self.get(client, f"{self._repo_api}/commits", params=params).json()
        commits = data.get("value") or []
        if not commits:
            raise SourceError(f"{self.src.name}: no commit found on {self._branch}")
        commit = commits[0]
        date = (commit.get("committer") or {}).get("date")
        return commit["commitId"], date

    def fetch(self, revision: str, revision_date: str | None) -> Snapshot:
        params = {
            "path": "/",
            "$format": "zip",
            "download": "true",
            "recursionLevel": "Full",
            "versionDescriptor.version": revision,
            "versionDescriptor.versionType": "commit",
            "api-version": self.src.api_version,
        }
        with self.client(timeout=300.0) as client:
            data = self.get(client, f"{self._repo_api}/items", params=params).content
        web = self.src.web_url or f"{self.src.base_url}/{self.src.project}/_git/{self.src.repo}"
        branch = self._branch

        def url_for(path: str) -> str:
            return f"{web}?path=/{quote(path)}&version=GB{quote(branch)}"

        return self.snapshot_from_zip(data, revision, revision_date, url_for)
