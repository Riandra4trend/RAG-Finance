"""Document text extraction: PDF (with per-page OCR fallback), DOCX, HTML and text.

OCR uses the free Tesseract engine (``ind+eng``) and runs only on pages whose text
layer is (almost) empty, so born-digital regulations never pay the OCR cost.
"""

import io
import logging
import shutil
import subprocess
import threading
from dataclasses import dataclass, field
from functools import lru_cache

from bs4 import BeautifulSoup

from backend.config.settings import Settings
from backend.core import error_codes as codes
from backend.core import messages
from backend.core.errors import ProcessingError
from backend.ingestion.chunking import PageText
from backend.ingestion.text import clean_text

logger = logging.getLogger(__name__)

# PDFium is not thread-safe: every pypdfium2 call in the process must be serialised.
# Downloads, OCR (a subprocess) and embedding still run concurrently.
PDFIUM_LOCK = threading.Lock()


@dataclass
class ParsedDocument:
    pages: list[PageText]
    page_count: int
    method: str
    ocr_pages: int = 0
    title: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(page.text for page in self.pages)

    @property
    def char_count(self) -> int:
        return sum(len(page.text) for page in self.pages)


class TesseractOcr:
    """Thin wrapper around the ``tesseract`` CLI (reads the image from stdin)."""

    def __init__(self, languages: str, dpi: int) -> None:
        self.languages = languages
        self.dpi = dpi

    @staticmethod
    @lru_cache(maxsize=1)
    def _installed_languages() -> frozenset[str]:
        binary = shutil.which("tesseract")
        if binary is None:
            return frozenset()
        try:
            completed = subprocess.run(
                [binary, "--list-langs"], capture_output=True, text=True, timeout=20, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return frozenset()
        lines = (completed.stdout or completed.stderr).splitlines()
        return frozenset(line.strip() for line in lines[1:] if line.strip())

    def availability(self) -> tuple[bool, str | None]:
        if shutil.which("tesseract") is None:
            return False, "Tesseract is not installed (e.g. `brew install tesseract tesseract-lang`)."
        try:
            import PIL  # noqa: F401
        except ImportError:
            return False, "Pillow is required to render PDF pages for OCR."
        missing = [lang for lang in self.languages.split("+") if lang not in self._installed_languages()]
        if missing:
            return False, f"Tesseract language data missing: {', '.join(missing)}."
        return True, None

    def recognize_png(self, png: bytes) -> str:
        binary = shutil.which("tesseract")
        if binary is None:
            raise ProcessingError(messages.TESSERACT_MISSING, stage="ocr")
        completed = subprocess.run(
            [binary, "stdin", "stdout", "-l", self.languages, "--psm", "6"],
            input=png,
            capture_output=True,
            timeout=180,
            check=False,
        )
        if completed.returncode != 0:
            logger.warning(
                "tesseract_failed",
                extra={"returncode": completed.returncode, "detail": completed.stderr.decode("utf-8", "ignore")[:300]},
            )
            raise ProcessingError(messages.TESSERACT_FAILED, stage="ocr")
        return completed.stdout.decode("utf-8", "ignore")


class DocumentParser:
    def __init__(self, settings: Settings, ocr: TesseractOcr | None = None) -> None:
        self.settings = settings
        self.ocr = ocr if ocr is not None else (
            TesseractOcr(settings.ocr_languages, settings.ocr_dpi)
            if settings.ocr_provider == "tesseract"
            else None
        )

    def parse(self, data: bytes, *, kind: str, file_index: int = 0) -> ParsedDocument:
        if kind == "pdf":
            return self._parse_pdf(data, file_index)
        if kind == "docx":
            return self._parse_docx(data, file_index)
        if kind == "html":
            return self._parse_html(data, file_index)
        if kind == "txt":
            return self._parse_txt(data, file_index)
        raise ProcessingError(messages.NO_PARSER.format(kind=kind), stage="parse")

    # -- PDF ----------------------------------------------------------------------------

    def _parse_pdf(self, data: bytes, file_index: int) -> ParsedDocument:
        with PDFIUM_LOCK:
            pages, needs_ocr, title, rendered = self._extract_pdf_text(data, file_index)
        warnings: list[str] = []
        ocr_pages = 0
        if needs_ocr:
            available, reason = self.ocr.availability() if self.ocr else (False, "OCR disabled")
            if available and self.ocr is not None:
                for index, png in rendered.items():
                    text = clean_text(self.ocr.recognize_png(png))
                    if len(text) > len(pages[index].text):
                        pages[index] = PageText(file_index, index + 1, text, "ocr")
                        ocr_pages += 1
                if len(needs_ocr) > self.settings.ocr_max_pages:
                    warnings.append(
                        f"OCR limited to {self.settings.ocr_max_pages} of {len(needs_ocr)} scanned pages."
                    )
            else:
                warnings.append(f"{len(needs_ocr)} page(s) have no text layer; OCR unavailable: {reason}")

        total_chars = sum(len(page.text) for page in pages)
        if total_chars < 50:
            raise ProcessingError(
                messages.PDF_NO_TEXT,
                stage="ocr" if needs_ocr else "parse",
                code=codes.NO_TEXT,
                suggested_action=messages.PDF_NO_TEXT_ACTION,
                details={"warnings": warnings},
            )
        method = "ocr" if ocr_pages == len(pages) else "mixed" if ocr_pages else "text"
        return ParsedDocument(pages, len(pages), method, ocr_pages, title, warnings)

    def _extract_pdf_text(
        self, data: bytes, file_index: int
    ) -> tuple[list[PageText], list[int], str | None, dict[int, bytes]]:
        """Text layer per page, plus rendered PNGs of pages that need OCR (lock held)."""
        import pypdfium2 as pdfium

        try:
            pdf = pdfium.PdfDocument(data)
        except pdfium.PdfiumError as exc:
            logger.warning("pdf_unreadable", extra={"detail": str(exc)})
            raise ProcessingError(messages.PDF_UNREADABLE, stage="parse", code=codes.PDF_UNREADABLE) from exc

        pages: list[PageText] = []
        needs_ocr: list[int] = []
        rendered: dict[int, bytes] = {}
        ocr_ready = self.ocr is not None and self.ocr.availability()[0]
        try:
            title = (pdf.get_metadata_dict() or {}).get("Title") or None
            for index in range(len(pdf)):
                page = pdf[index]
                textpage = page.get_textpage()
                text = textpage.get_text_range()
                textpage.close()
                cleaned = clean_text(text)
                if len(cleaned) < self.settings.ocr_min_chars_per_page:
                    needs_ocr.append(index)
                    if ocr_ready and len(rendered) < self.settings.ocr_max_pages:
                        bitmap = page.render(scale=self.settings.ocr_dpi / 72)
                        buffer = io.BytesIO()
                        bitmap.to_pil().save(buffer, format="PNG")
                        rendered[index] = buffer.getvalue()
                pages.append(PageText(file_index, index + 1, cleaned, "text"))
                page.close()
        finally:
            pdf.close()
        return pages, needs_ocr, title, rendered

    # -- DOCX ---------------------------------------------------------------------------

    def _parse_docx(self, data: bytes, file_index: int) -> ParsedDocument:
        import docx

        try:
            document = docx.Document(io.BytesIO(data))
        except Exception as exc:  # python-docx raises several exception types
            logger.warning("docx_unreadable", extra={"detail": f"{type(exc).__name__}: {exc}"})
            raise ProcessingError(messages.DOCX_UNREADABLE, stage="parse") from exc
        parts = [paragraph.text for paragraph in document.paragraphs]
        for table in document.tables:
            for row in table.rows:
                parts.append(" | ".join(cell.text.strip() for cell in row.cells))
        text = clean_text("\n".join(parts))
        title = document.core_properties.title or None
        return ParsedDocument([PageText(file_index, 0, text, "docx")], 1, "docx", title=title)

    # -- HTML ---------------------------------------------------------------------------

    def _parse_html(self, data: bytes, file_index: int) -> ParsedDocument:
        soup = BeautifulSoup(data, "html.parser")
        title = soup.title.get_text(strip=True) if soup.title else None
        for element in soup(["script", "style", "noscript", "nav", "header", "footer", "form", "iframe"]):
            element.decompose()
        for br in soup.find_all("br"):
            br.replace_with("\n")
        block_tags = ["p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "td"]
        for tag in soup.find_all(block_tags):
            tag.insert_before("\n")
            tag.insert_after("\n")
        text = clean_text(soup.get_text())
        return ParsedDocument([PageText(file_index, 0, text, "html")], 1, "html", title=title)

    # -- Plain text ---------------------------------------------------------------------

    def _parse_txt(self, data: bytes, file_index: int) -> ParsedDocument:
        try:
            decoded = data.decode("utf-8")
        except UnicodeDecodeError:
            decoded = data.decode("latin-1")
        return ParsedDocument([PageText(file_index, 0, clean_text(decoded), "txt")], 1, "txt")
