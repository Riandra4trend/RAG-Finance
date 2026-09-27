"""File validation for downloaded and uploaded documents.

The declared MIME type and file extension are never trusted on their own: the content
is sniffed from magic bytes, archives are checked for zip bombs, and only document
formats the parsers support are accepted.
"""

import io
import re
import zipfile
from dataclasses import dataclass

from backend.core.errors import ProcessingError

SUPPORTED_KINDS = {"pdf", "docx", "html", "txt"}
_EXTENSION_KIND = {
    "pdf": "pdf",
    "docx": "docx",
    "html": "html",
    "htm": "html",
    "txt": "txt",
    "md": "txt",
}
_MIME = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "html": "text/html",
    "txt": "text/plain",
}
_DANGEROUS_PREFIXES = (b"MZ", b"\x7fELF", b"\xca\xfe\xba\xbe", b"#!")
_MAX_ZIP_ENTRIES = 5000
_MAX_ZIP_UNCOMPRESSED = 250 * 1024 * 1024


@dataclass(frozen=True)
class DetectedFile:
    kind: str
    mime_type: str
    size: int


def sniff_kind(data: bytes) -> str | None:
    head = data[:2048]
    if head.startswith(b"%PDF-") or b"%PDF-" in head[:1024]:
        return "pdf"
    if head.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                if "word/document.xml" in archive.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            return None
        return None
    lowered = head.lower().lstrip()
    if lowered.startswith((b"<!doctype html", b"<html")) or b"<html" in lowered[:512] or b"<body" in lowered:
        return "html"
    # HTML fragments (e.g. a regulation body extracted from an official page).
    tags = len(re.findall(rb"<(?:div|p|span|table|tr|td|br|h[1-6]|ol|ul|li|strong|em)\b", lowered))
    if lowered.startswith(b"<") and tags >= 3:
        return "html"
    if _looks_like_text(head):
        return "txt"
    return None


def _looks_like_text(sample: bytes) -> bool:
    if not sample:
        return False
    if b"\x00" in sample:
        return False
    try:
        decoded = sample.decode("utf-8")
    except UnicodeDecodeError:
        try:
            decoded = sample.decode("latin-1")
        except UnicodeDecodeError:
            return False
    control = sum(1 for char in decoded if ord(char) < 32 and char not in "\n\r\t\f")
    return control / max(1, len(decoded)) < 0.02


def validate_document(
    data: bytes,
    *,
    filename: str | None = None,
    max_bytes: int,
    allowed_extensions: list[str] | None = None,
    stage: str = "validate",
    kind_hint: str | None = None,
) -> DetectedFile:
    if not data:
        raise ProcessingError("The file is empty.", stage=stage, code="empty_file")
    if len(data) > max_bytes:
        raise ProcessingError(
            f"The file is {len(data) / 1_048_576:.1f} MB, above the {max_bytes / 1_048_576:.0f} MB limit.",
            stage=stage,
            code="file_too_large",
            suggested_action="Increase MAX_UPLOAD_MB / MAX_DOWNLOAD_MB or split the document.",
        )
    if data.startswith(_DANGEROUS_PREFIXES):
        raise ProcessingError("Executable content is not accepted.", stage=stage, code="unsafe_file")

    if filename and allowed_extensions is not None:
        extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if extension not in allowed_extensions:
            raise ProcessingError(
                f"Files with extension '.{extension}' are not accepted.",
                stage=stage,
                code="unsupported_extension",
                suggested_action=f"Upload one of: {', '.join(sorted(allowed_extensions))}.",
            )
        declared_kind = _EXTENSION_KIND.get(extension)
    else:
        declared_kind = None

    kind = sniff_kind(data)
    if kind == "txt" and kind_hint == "html" and data.lstrip()[:1] == b"<":
        kind = "html"
    if kind is None:
        raise ProcessingError(
            "The file content is not a supported document (PDF, DOCX, HTML or text).",
            stage=stage,
            code="unsupported_content",
        )
    if declared_kind and declared_kind != kind and not (declared_kind == "txt" and kind == "html"):
        raise ProcessingError(
            f"The file extension says {declared_kind.upper()} but the content is {kind.upper()}.",
            stage=stage,
            code="content_mismatch",
        )
    if kind == "docx":
        _check_zip_bomb(data, stage)
    return DetectedFile(kind=kind, mime_type=_MIME[kind], size=len(data))


def _check_zip_bomb(data: bytes, stage: str) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
        if len(infos) > _MAX_ZIP_ENTRIES:
            raise ProcessingError("The DOCX archive has too many entries.", stage=stage, code="unsafe_file")
        total = sum(info.file_size for info in infos)
        if total > _MAX_ZIP_UNCOMPRESSED:
            raise ProcessingError("The DOCX archive expands to an unsafe size.", stage=stage, code="unsafe_file")
