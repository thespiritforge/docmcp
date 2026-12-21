"""Turn raw files into indexable documents.

A corpus follows the documentation repository skeleton when it has a
`MANIFEST.md` and documents with the `owns` / `open-when` frontmatter. Other
repositories and converted pages are indexed too: missing fields fall back to
the title and the first paragraph, and `frontmatter_ok` records the gap.
"""

from __future__ import annotations

import hashlib
import posixpath
import re
from dataclasses import dataclass, field

FRONTMATTER_FIELDS = ("owns", "open-when", "type")
MAX_FALLBACK_OWNS = 200
FILL_MARKER = "{{FILL:"
MARKDOWN_SUFFIXES = (".md", ".markdown")


@dataclass
class RawFile:
    """A file as fetched from a source, path relative to the source root."""

    path: str
    text: str
    url: str | None = None


@dataclass
class Document:
    corpus: str
    path: str
    theme: str
    title: str
    owns: str
    open_when: str
    doc_type: str
    body: str
    size_chars: int
    trust: str
    frontmatter_ok: bool
    url: str | None = None

    @property
    def content_hash(self) -> str:
        return hashlib.sha256(self.body.encode("utf-8")).hexdigest()


@dataclass
class Snapshot:
    """Everything one sync produced for a corpus."""

    corpus: str
    commit: str
    commit_date: str | None
    location: str
    description: str | None
    documents: list[Document] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def decode_text(data: bytes) -> tuple[str, bool]:
    """Decode UTF-8, dropping a BOM. Returns (text, valid_utf8)."""
    try:
        return data.decode("utf-8-sig"), True
    except UnicodeDecodeError:
        return data.decode("utf-8", errors="replace"), False


def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def parse_frontmatter(text: str) -> tuple[dict[str, str], str, bool]:
    """Split the frontmatter from the body.

    Each line of the block is cut at its first colon, as the writing rules
    define it. Returns (fields, body, well_formed); well_formed is False when
    the block is missing, unclosed or carries anything but the known fields.
    """
    text = normalize_newlines(text)
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text, False
    try:
        end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    except StopIteration:
        return {}, text, False
    fields: dict[str, str] = {}
    ok = True
    for line in lines[1:end]:
        key, sep, value = line.partition(":")
        key = key.strip()
        if not sep or key not in FRONTMATTER_FIELDS or key in fields:
            ok = False
            continue
        fields[key] = value.strip()
    if not fields.get("owns") or not fields.get("open-when"):
        ok = False
    body = "\n".join(lines[end + 1 :]).lstrip("\n")
    return fields, body, ok


def first_heading(body: str) -> str | None:
    in_code = False
    for line in body.split("\n"):
        if line.lstrip().startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if not in_code and line.startswith("# "):
            return line[2:].strip()
    return None


def first_paragraph(body: str) -> str:
    in_code = False
    para: list[str] = []
    for line in body.split("\n"):
        stripped = line.strip()
        if stripped.startswith(("```", "~~~")):
            in_code = not in_code
            continue
        if in_code or stripped.startswith("#") or stripped.startswith("---"):
            if para:
                break
            continue
        if not stripped:
            if para:
                break
            continue
        para.append(stripped)
    text = " ".join(para)
    if len(text) > MAX_FALLBACK_OWNS:
        text = text[: MAX_FALLBACK_OWNS - 1].rstrip() + "…"
    return text


def manifest_subject(text: str) -> str | None:
    """Return the `## Subject` section of a MANIFEST.md, unless still a placeholder."""
    text = normalize_newlines(text)
    match = re.search(r"^##\s+Subject\s*$(.*?)(?=^##\s|\Z)", text, flags=re.M | re.S)
    if not match:
        return None
    subject = " ".join(match.group(1).split())
    if not subject or FILL_MARKER in subject:
        return None
    return subject


def readme_summary(text: str) -> str | None:
    _, body, _ = parse_frontmatter(text)
    summary = first_paragraph(body)
    return summary or None


def is_markdown(path: str) -> bool:
    return path.lower().endswith(MARKDOWN_SUFFIXES)


def select_prefix(path: str, prefixes: list[str]) -> str | None:
    """Return the configured prefix that contains `path`, if any."""
    for prefix in prefixes:
        if path.startswith(prefix):
            return prefix
    return None


def is_excluded(path: str, exclude: list[str]) -> bool:
    if path.startswith("tmp/") or "/tmp/" in f"/{path}":
        return True
    for pattern in exclude:
        if path == pattern or path.startswith(pattern.rstrip("/") + "/"):
            return True
    return False


def safe_path(path: str) -> str | None:
    """Normalize an archive member path; None if it escapes the root."""
    path = path.replace("\\", "/")
    if path.startswith("/") or re.match(r"^[A-Za-z]:", path):
        return None
    norm = posixpath.normpath(path)
    if norm.startswith("../") or norm == ".." or norm == ".":
        return None
    return norm


def build_document(corpus: str, raw: RawFile, theme: str, trust: str) -> Document:
    fields, body, ok = parse_frontmatter(raw.text)
    title = first_heading(body) or posixpath.splitext(posixpath.basename(raw.path))[0]
    owns = fields.get("owns") or first_paragraph(body) or title
    return Document(
        corpus=corpus,
        path=raw.path,
        theme=theme,
        title=title,
        owns=owns,
        open_when=fields.get("open-when", ""),
        doc_type=fields.get("type", ""),
        body=body,
        size_chars=len(normalize_newlines(raw.text)),
        trust=trust,
        frontmatter_ok=ok,
        url=raw.url,
    )


def theme_of(path: str, prefix: str) -> str:
    rel = path[len(prefix) :] if prefix else path
    return posixpath.dirname(rel)
