import io
import zipfile

import pytest

from backend.core.errors import ProcessingError
from backend.ingestion.validation import sniff_kind, validate_document

ALLOWED = ["pdf", "docx", "txt", "md", "html", "htm"]


def docx_bytes(extra_entries: int = 0) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", "<w:document/>")
        for index in range(extra_entries):
            archive.writestr(f"word/media/{index}.bin", b"")
    return buffer.getvalue()


def plain_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("readme.txt", "hello")
    return buffer.getvalue()


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n1 0 obj", "pdf"),
        (b"\n\n%PDF-1.4 leading whitespace", "pdf"),
        (b"<!DOCTYPE html><html><body>x</body></html>", "html"),
        (b"  <html lang='id'><p>x</p></html>", "html"),
        (b'<div class="field--name-body"><p>Pasal 1</p><span>x</span></div>', "html"),
        (b"<p>only one tag</p>", "txt"),
        ("Pasal 1\nKetentuan umum – perpajakan".encode(), "txt"),
        ("caf\xe9".encode("latin-1"), "txt"),
        (b"\x00\x01\x02\x03binary", None),
        (b"PK\x03\x04garbage-not-a-zip", None),
    ],
)
def test_sniff_kind(data: bytes, expected: str | None) -> None:
    assert sniff_kind(data) == expected


def test_sniff_docx_vs_plain_zip() -> None:
    assert sniff_kind(docx_bytes()) == "docx"
    assert sniff_kind(plain_zip()) is None


def code(**kwargs) -> str:  # noqa: ANN003
    with pytest.raises(ProcessingError) as info:
        validate_document(**kwargs)
    return info.value.code


def test_accepts_supported_documents() -> None:
    assert validate_document(b"%PDF-1.4 x", filename="a.pdf", max_bytes=100, allowed_extensions=ALLOWED).kind == "pdf"
    detected = validate_document(docx_bytes(), filename="a.docx", max_bytes=10_000, allowed_extensions=ALLOWED)
    assert (detected.kind, detected.mime_type) == (
        "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert validate_document(b"Pasal 1", filename="notes.md", max_bytes=100, allowed_extensions=ALLOWED).kind == "txt"
    assert validate_document(b"Pasal 1", filename="a.txt", max_bytes=100, allowed_extensions=ALLOWED).size == 7


def test_txt_extension_with_html_content_is_accepted_as_html() -> None:
    html = b"<div><p>a</p><span>b</span></div>"
    assert validate_document(html, filename="a.txt", max_bytes=100, allowed_extensions=ALLOWED).kind == "html"


def test_kind_hint_turns_small_fragment_into_html() -> None:
    assert validate_document(b"<p>x</p>", max_bytes=100, kind_hint="html").kind == "html"
    assert validate_document(b"<p>x</p>", max_bytes=100).kind == "txt"


def test_rejections() -> None:
    assert code(data=b"", max_bytes=10) == "empty_file"
    assert code(data=b"x" * 11, max_bytes=10) == "file_too_large"
    for header in (b"MZ\x90\x00", b"\x7fELF\x02", b"#!/bin/sh\nrm -rf /"):
        assert code(data=header + b" payload", filename="a.pdf", max_bytes=100, allowed_extensions=ALLOWED) == "unsafe_file"
    assert code(data=b"hello", filename="setup.exe", max_bytes=100, allowed_extensions=ALLOWED) == "unsupported_extension"
    assert code(data=b"hello", filename="noextension", max_bytes=100, allowed_extensions=ALLOWED) == "unsupported_extension"
    assert code(data=b"plain text", filename="a.pdf", max_bytes=100, allowed_extensions=ALLOWED) == "content_mismatch"
    assert code(data=b"%PDF-1.4 x", filename="a.txt", max_bytes=100, allowed_extensions=ALLOWED) == "content_mismatch"
    assert code(data=b"\x00\x01\x02", max_bytes=100) == "unsupported_content"


def test_size_error_mentions_limit_and_action() -> None:
    with pytest.raises(ProcessingError) as info:
        validate_document(b"x" * (3 * 1_048_576), max_bytes=2 * 1_048_576, stage="upload")
    error = info.value
    assert error.stage == "upload" and error.status_code == 422
    assert "2 MB limit" in error.message
    # The action names the limit, never an environment variable (clients never see those).
    assert error.suggested_action and "size limit" in error.suggested_action
    assert "MAX_UPLOAD_MB" not in error.suggested_action


def test_docx_zip_bomb_guard(monkeypatch: pytest.MonkeyPatch) -> None:
    import backend.ingestion.validation as validation

    monkeypatch.setattr(validation, "_MAX_ZIP_ENTRIES", 5)
    assert code(data=docx_bytes(extra_entries=10), filename="a.docx", max_bytes=100_000,
                allowed_extensions=ALLOWED) == "unsafe_file"
