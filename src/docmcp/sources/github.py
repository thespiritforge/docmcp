"""GitHub and GitHub Enterprise repositories."""

from __future__ import annotations

from urllib.parse import quote

from ..documents import Snapshot
from .base import Source


class GitHubSource(Source):
    """Downloads the repository at one commit through the zipball endpoint.

    `base_url` is the API root: `https://api.github.com` by default, or
    `https://<host>/api/v3` for GitHub Enterprise Server.
    """

    @property
    def _api(self) -> str:
        return self.src.base_url or "https://api.github.com"

    @property
    def location(self) -> str:
        return f"{self.src.slug}@{self.src.ref}"

    def head(self) -> tuple[str, str | None]:
        url = f"{self._api}/repos/{self.src.slug}/commits/{quote(self.src.ref, safe='')}"
        with self.client() as client:
            data = self.get(client, url, headers={"Accept": "application/vnd.github+json"}).json()
        date = ((data.get("commit") or {}).get("committer") or {}).get("date")
        return data["sha"], date

    def fetch(self, revision: str, revision_date: str | None) -> Snapshot:
        url = f"{self._api}/repos/{self.src.slug}/zipball/{revision}"
        with self.client(timeout=300.0) as client:
            data = self.get(client, url).content
        web = self.src.web_url or f"https://github.com/{self.src.slug}"

        def url_for(path: str) -> str:
            return f"{web}/blob/{revision}/{quote(path)}"

        return self.snapshot_from_zip(data, revision, revision_date, url_for, strip_top_dir=True)
