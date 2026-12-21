from docmcp.documents import first_paragraph, manifest_subject, parse_frontmatter, safe_path

from .conftest import MANIFEST


def test_frontmatter_ok():
    fields, body, ok = parse_frontmatter("---\nowns: a thing: with colon\nopen-when: x.\n---\n\n# T\n")
    assert ok
    assert fields == {"owns": "a thing: with colon", "open-when": "x."}
    assert body.startswith("# T")


def test_frontmatter_crlf_and_unknown_field():
    fields, _, ok = parse_frontmatter("---\r\nowns: a\r\nopen-when: b\r\nauthor: me\r\n---\r\nbody")
    assert fields["owns"] == "a" and not ok


def test_frontmatter_missing_or_unclosed():
    assert parse_frontmatter("# Title\n")[2] is False
    fields, body, ok = parse_frontmatter("---\nowns: a\n")
    assert not ok and fields == {} and body.startswith("---")


def test_frontmatter_duplicate_field():
    fields, _, ok = parse_frontmatter("---\nowns: a\nowns: b\nopen-when: c\n---\n")
    assert fields["owns"] == "a" and not ok


def test_manifest_subject():
    assert manifest_subject(MANIFEST) == "The AI platform: gateway, models and how teams use them."
    assert manifest_subject("## Subject\n\n{{FILL: one or two sentences}}\n") is None


def test_first_paragraph_skips_code_and_headings():
    assert first_paragraph("# T\n\n```\ncode\n```\n\nReal text\nnext line.\n\nOther") == "Real text next line."


def test_safe_path():
    assert safe_path("doc/a.md") == "doc/a.md"
    assert safe_path("../etc/passwd") is None
    assert safe_path("/abs") is None
    assert safe_path("C:/x") is None
    assert safe_path("doc\\a.md") == "doc/a.md"
