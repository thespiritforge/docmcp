"""Confluence Data Center / Server pages, converted to markdown.

A source is one root page and its descendants down to `depth`
(0 = the root page only, -1 = no limit). Pages carry no frontmatter, so the
corpus is marked `converted`: `owns` falls back to the first paragraph.
"""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from dataclasses import dataclass

from bs4 import BeautifulSoup
from markdownify import markdownify

from ..documents import RawFile, Snapshot
from .base import Source

PAGE_LIMIT = 50
ADMONITIONS = {"info": "Info", "note": "Note", "warning": "Warning", "tip": "Tip", "panel": ""}
CODE_MACRO_RE = re.compile(
    r'<ac:structured-macro[^>]*ac:name="(?:code|noformat)"[^>]*>(.*?)</ac:structured-macro>',
    re.S,
)
LANG_RE = re.compile(r'<ac:parameter ac:name="language">([^<]*)</ac:parameter>')
CDATA_RE = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.S)


@dataclass
class Page:
    id: str
    title: str
    version: int
    when: str | None
    storage: str
    ancestors: list[str]


def slugify(text: str) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:60].strip("-") or "page"


def storage_to_markdown(storage: str) -> str:
    """Convert Confluence storage format (XHTML with ac: macros) to markdown."""

    def code_block(match: re.Match[str]) -> str:
        inner = match.group(1)
        lang = LANG_RE.search(inner)
        cdata = CDATA_RE.search(inner)
        code = cdata.group(1) if cdata else ""
        cls = f' class="language-{html.escape(lang.group(1).strip())}"' if lang else ""
        return f"<pre><code{cls}>{html.escape(code)}</code></pre>"

    storage = CODE_MACRO_RE.sub(code_block, storage)
    storage = CDATA_RE.sub(lambda m: html.escape(m.group(1)), storage)
    soup = BeautifulSoup(f"<div>{storage}</div>", "html.parser")

    for macro in soup.find_all("ac:structured-macro"):
        name = macro.get("ac:name", "")
        body = macro.find("ac:rich-text-body")
        for param in macro.find_all("ac:parameter"):
            param.decompose()
        if name in ADMONITIONS and body is not None:
            quote = soup.new_tag("blockquote")
            label = ADMONITIONS[name]
            if label:
                head = soup.new_tag("p")
                strong = soup.new_tag("strong")
                strong.string = f"{label}:"
                head.append(strong)
                quote.append(head)
            for child in list(body.children):
                quote.append(child.extract())
            macro.replace_with(quote)
        elif body is not None:
            body.unwrap()
            macro.unwrap()
        else:
            macro.decompose()

    for link in soup.find_all("ac:link"):
        page = link.find("ri:page")
        text_node = link.find("ac:plain-text-link-body") or link.find("ac:link-body")
        text = text_node.get_text() if text_node else (page.get("ri:content-title", "") if page else "")
        link.replace_with(str(text or ""))
    for image in soup.find_all("ac:image"):
        image.decompose()
    for tag in soup.find_all(lambda t: t.name and ":" in t.name):
        tag.unwrap()

    markdown = markdownify(str(soup), heading_style="ATX", bullets="-", code_language_callback=_code_lang)
    markdown = re.sub(r"\n{3,}", "\n\n", markdown)
    return markdown.strip() + "\n"


def _code_lang(el) -> str | None:
    code = el.find("code") if el else None
    classes = (code.get("class") if code else None) or []
    for cls in classes:
        if cls.startswith("language-"):
            return cls[len("language-") :]
    return None


class ConfluenceSource(Source):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._pages: list[Page] | None = None
        self._revision: str | None = None

    @property
    def location(self) -> str:
        return f"{self.src.base_url} space {self.src.space} page {self.src.page_id}"

    def _content_url(self, page_id: str) -> str:
        return f"{self.src.base_url}/rest/api/content/{page_id}"

    def _walk(self) -> list[Page]:
        expand = "body.storage,version,ancestors"
        pages: list[Page] = []
        with self.client() as client:
            root = self.get(client, self._content_url(self.src.page_id or ""), params={"expand": expand}).json()
            queue = [(self._page(root), 0)]
            while queue:
                page, level = queue.pop(0)
                pages.append(page)
                if self.src.depth >= 0 and level >= self.src.depth:
                    continue
                start = 0
                while True:
                    data = self.get(
                        client,
                        f"{self._content_url(page.id)}/child/page",
                        params={"expand": expand, "start": start, "limit": PAGE_LIMIT},
                    ).json()
                    results = data.get("results") or []
                    queue.extend((self._page(child), level + 1) for child in results)
                    if len(results) < PAGE_LIMIT:
                        break
                    start += PAGE_LIMIT
        return pages

    @staticmethod
    def _page(data: dict) -> Page:
        version = data.get("version") or {}
        return Page(
            id=str(data["id"]),
            title=data.get("title") or str(data["id"]),
            version=int(version.get("number") or 0),
            when=version.get("when"),
            storage=((data.get("body") or {}).get("storage") or {}).get("value") or "",
            ancestors=[str(a["id"]) for a in data.get("ancestors") or []],
        )

    def head(self) -> tuple[str, str | None]:
        pages = self._walk()
        digest = hashlib.sha256()
        for page in sorted(pages, key=lambda p: p.id):
            digest.update(f"{page.id}:{page.version};".encode())
        dates = [p.when for p in pages if p.when]
        self._pages, self._revision = pages, digest.hexdigest()[:40]
        return self._revision, max(dates) if dates else None

    def fetch(self, revision: str, revision_date: str | None) -> Snapshot:
        if self._pages is None or self._revision != revision:
            self.head()
        assert self._pages is not None
        titles = {p.id: p.title for p in self._pages}
        root = self.src.page_id
        files = []
        for page in self._pages:
            chain = page.ancestors
            if root in chain:
                chain = chain[chain.index(root) + 1 :]
            elif page.id == root:
                chain = []
            theme = "/".join(slugify(titles.get(a, a)) for a in chain if a in titles)
            name = f"{slugify(page.title)}-{page.id}.md"
            path = f"{theme}/{name}" if theme else name
            text = f"# {page.title}\n\n{storage_to_markdown(page.storage)}"
            url = f"{self.src.base_url}/pages/viewpage.action?pageId={page.id}"
            files.append(RawFile(path=path, text=text, url=url))
        return self.snapshot_from_files(files, revision, revision_date)
