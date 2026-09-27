"""Legal-structure-aware chunking for Indonesian regulations.

Strategy (primary -> fallback):

1. **Legal structure.** Documents are segmented along BAB / Bagian / Paragraf / Pasal
   (or Diktum for *Keputusan*, Roman-numeral sections for *Surat Edaran*), with separate
   zones for the preamble (Menimbang/Mengingat), closing, elucidation (Penjelasan) and
   attachments (Lampiran). The hierarchy is kept as chunk metadata and as a contextual
   heading, so every chunk remains understandable on its own.
2. **Semantic units.** A Pasal that is too long is split at ayat boundaries; an ayat
   that is too long at huruf/angka boundaries; then at sentence boundaries.
3. **Token windows.** Only text that is still too long is cut into fixed windows, and
   only there is (configurable) overlap applied - legal structure already provides
   continuity, so structural splits carry no overlap.

PDF artefacts specific to Indonesian regulations are removed first: running headers,
"- 2 -" page numbers, the catch-word at the bottom of each page ("Pasal 3 . . ."),
e-signature disclaimers and the "Cukup jelas." filler in elucidations.
"""

import re
from collections import Counter
from dataclasses import dataclass, field

from backend.ingestion.legal_metadata import smart_title
from backend.ingestion.text import clean_text, estimate_tokens, sha256_text

# ---------------------------------------------------------------------------------------
# Input / output types
# ---------------------------------------------------------------------------------------


@dataclass
class PageText:
    file_index: int
    page_number: int
    text: str
    method: str = "text"


@dataclass
class ChunkDraft:
    index: int
    chunk_type: str
    heading: str
    text: str
    token_count: int
    page_start: int | None
    page_end: int | None
    file_index: int = 0
    chapter: str | None = None
    chapter_title: str | None = None
    section: str | None = None
    section_title: str | None = None
    subsection: str | None = None
    article: str | None = None
    article_end: str | None = None
    paragraph: str | None = None
    clause: str | None = None
    hierarchy: str | None = None

    @property
    def embedding_input(self) -> str:
        return f"{self.heading}\n\n{self.text}" if self.heading else self.text

    @property
    def content_hash(self) -> str:
        return sha256_text(self.embedding_input)

    @property
    def location_label(self) -> str:
        parts: list[str] = []
        if self.chunk_type == "elucidation":
            parts.append("Penjelasan")
        if self.article:
            label = self.article
            if self.article_end and self.article_end != self.article:
                label += f"–{self.article_end.replace('Pasal ', '')}"
            parts.append(label)
        if self.paragraph:
            parts.append(f"ayat {self.paragraph}")
        if self.clause:
            parts.append(self.clause)
        if not parts and self.chapter:
            parts.append(self.chapter)
        return " ".join(parts)


@dataclass
class _Line:
    text: str
    file_index: int
    page: int


@dataclass
class _Block:
    zone: str
    lines: list[_Line] = field(default_factory=list)
    chapter: str | None = None
    chapter_title: str | None = None
    section: str | None = None
    section_title: str | None = None
    subsection: str | None = None
    subsection_title: str | None = None
    article: str | None = None
    article_end: str | None = None
    parent_article: str | None = None
    amended_law: str | None = None
    label: str | None = None

    def token_count(self) -> int:
        return estimate_tokens(" ".join(line.text for line in self.lines))


# ---------------------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------------------

_ORDINALS = (
    r"KESATU|KEDUA|KETIGA|KEEMPAT|KELIMA|KEENAM|KETUJUH|KEDELAPAN|KESEMBILAN|KESEPULUH|"
    r"KESEBELAS|KE(?:DUA|TIGA|EMPAT|LIMA|ENAM|TUJUH|DELAPAN|SEMBILAN)\s+BELAS|"
    r"KE(?:DUA|TIGA|EMPAT)\s+PULUH(?:\s+\w+)?"
)
BAB_RE = re.compile(r"^BAB\s+([IVXLCDM]+|\d+)\b\.?\s*(.*)$")
BAGIAN_RE = re.compile(r"^Bagian\s+(Ke[a-z]+(?:\s+(?:Belas|Puluh)(?:\s+[A-Za-z]+)?)?)\s*$", re.I)
PARAGRAF_RE = re.compile(r"^Paragraf\s+(\d+|[IVXLC]+)\s*$", re.I)
PASAL_RE = re.compile(r"^Pasal\s+(\d+[A-Z]?(?:\.\d+)?|[IVXLC]+)\s*$")
DIKTUM_RE = re.compile(rf"^({_ORDINALS})\s*:\s*(.*)$")
PENJELASAN_RE = re.compile(r"^PENJELASAN(?:\s+ATAS\b.*)?$")
LAMPIRAN_RE = re.compile(r"^LAMPIRAN\b")
CLOSING_RE = re.compile(
    r"^(?:Ditetapkan\s+di\b|Agar\s+setiap\s+orang\s+mengetahuinya|Diundangkan\s+di\b)"
)
ROMAN_SECTION_RE = re.compile(r"^([IVX]{1,5})\.\s+([A-Z][A-Z0-9 ,/()&\-]{2,})$")
AYAT_RE = re.compile(r"^\((\d+[a-z]?)\)\s+")
HURUF_RE = re.compile(r"^([a-z])\.\s+")
ANGKA_RE = re.compile(r"^(\d{1,3})\.\s+")
ELUCIDATION_SUBHEAD_RE = re.compile(r"^(?:Ayat\s*\(\d+[a-z]?\)|Huruf\s+[a-z]|Angka\s+\d+[A-Z]?)\s*$")
CUKUP_JELAS_RE = re.compile(r"^Cukup\s+jelas\.?$", re.I)
INSTRUCTION_RE = re.compile(
    r"^\d{1,3}\.\s+(?:Ketentuan|Di\s+antara|Judul|Penjelasan|Lampiran|Bab|Pasal|Bagian|Paragraf)\b"
)

_PAGE_NUMBER_RE = re.compile(
    r"^(?:-\s*\d{1,4}\s*-|\d{1,4}|halaman\s+\d+(?:\s+dari\s+\d+)?|\d+\s*/\s*\d+|page\s+\d+(?:\s+of\s+\d+)?)$",
    re.I,
)
_CATCHWORD_RE = re.compile(r"(?:\.\s*){3,}$|…$")
_BOILERPLATE_RE = re.compile(
    r"^(?:Dokumen ini telah ditandatangani|elektronik, silakan pindai|Ditandatangani secara elektronik"
    r"|http://tipettd/?|www\.[\w.-]+\.go\.id/?$|https?://\S+$|Salinan sesuai dengan aslinya)",
    re.I,
)

_NEW_SEGMENT_RE = re.compile(
    r"^(?:\(\d+[a-z]?\)\s|[a-z]\.\s|\d{1,3}\.\s|Menimbang\b|Mengingat\b|MEMUTUSKAN\b|Menetapkan\b"
    r"|Ayat\s*\(|Huruf\s+[a-z]\s*$|Angka\s+\d)"
)


# ---------------------------------------------------------------------------------------
# Chunker
# ---------------------------------------------------------------------------------------


class LegalChunker:
    def __init__(
        self,
        *,
        target_tokens: int = 380,
        max_tokens: int = 700,
        min_tokens: int = 60,
        overlap_tokens: int = 40,
    ) -> None:
        self.target_tokens = target_tokens
        self.max_tokens = max_tokens
        self.min_tokens = min_tokens
        self.overlap_tokens = overlap_tokens

    # -- public -------------------------------------------------------------------------

    def chunk(self, pages: list[PageText], *, doc_label: str = "") -> list[ChunkDraft]:
        lines = self.prepare_lines(pages)
        if not lines:
            return []
        if self._looks_structured(lines):
            blocks = self._segment(lines)
        else:
            blocks = self._segment_plain(lines)
        blocks = self._merge_small_blocks(blocks)
        drafts: list[ChunkDraft] = []
        for block in blocks:
            drafts.extend(self._block_to_chunks(block, doc_label))
        for index, draft in enumerate(drafts):
            draft.index = index
        return drafts

    # -- line preparation ---------------------------------------------------------------

    def prepare_lines(self, pages: list[PageText]) -> list[_Line]:
        per_page: list[tuple[PageText, list[str]]] = []
        for page in pages:
            text = clean_text(page.text)
            raw_lines = [line.strip() for line in text.split("\n") if line.strip()]
            per_page.append((page, raw_lines))

        boilerplate = self._repeating_edge_lines(per_page)
        result: list[_Line] = []
        for page, raw_lines in per_page:
            kept = list(raw_lines)
            # Page numbers and catch-words live at the page edges.
            while kept and _PAGE_NUMBER_RE.match(kept[0]):
                kept.pop(0)
            while kept and _PAGE_NUMBER_RE.match(kept[-1]):
                kept.pop()
            if kept and _CATCHWORD_RE.search(kept[-1]) and len(kept[-1]) < 120:
                kept.pop()
            for line in kept:
                if _BOILERPLATE_RE.match(line):
                    continue
                if (page.file_index, _edge_key(line)) in boilerplate:
                    continue
                result.append(_Line(line, page.file_index, page.page_number))
        return result

    def _repeating_edge_lines(
        self, per_page: list[tuple[PageText, list[str]]]
    ) -> set[tuple[int, str]]:
        counts: Counter[tuple[int, str]] = Counter()
        pages_per_file: Counter[int] = Counter()
        for page, lines in per_page:
            pages_per_file[page.file_index] += 1
            edges = set(lines[:2] + lines[-2:])
            for line in edges:
                key = _edge_key(line)
                if key and len(key) > 3:
                    counts[(page.file_index, key)] += 1
        repeating: set[tuple[int, str]] = set()
        for (file_index, key), count in counts.items():
            total = pages_per_file[file_index]
            if total >= 3 and count >= max(3, int(total * 0.5)):
                # Never treat structural headings as boilerplate.
                if not re.match(r"^(pasal|bab|bagian|paragraf)\b", key):
                    repeating.add((file_index, key))
        return repeating

    # -- segmentation -------------------------------------------------------------------

    @staticmethod
    def _looks_structured(lines: list[_Line]) -> bool:
        markers = sum(
            1
            for line in lines
            if PASAL_RE.match(line.text) or DIKTUM_RE.match(line.text) or BAB_RE.match(line.text)
        )
        romans = sum(1 for line in lines if ROMAN_SECTION_RE.match(line.text))
        return markers >= 2 or romans >= 2

    def _segment(self, lines: list[_Line]) -> list[_Block]:
        blocks: list[_Block] = []
        zone = "preamble"
        ctx: dict[str, str | None] = {
            "chapter": None,
            "chapter_title": None,
            "section": None,
            "section_title": None,
            "subsection": None,
            "subsection_title": None,
            "parent_article": None,
        }
        current = _Block(zone=zone, label="Pembukaan")
        pending_title: str | None = None  # which context field expects a title line
        index = 0
        # Amendment/omnibus documents embed the amended articles inside a host article
        # ("Pasal I" or UU HPP's "Pasal 2"). Track the host to label embedded articles.
        host_number: str | None = None
        host_block: _Block | None = None
        amended_law: str | None = None

        def flush() -> None:
            nonlocal current
            if current.lines:
                blocks.append(current)

        def new_block(**kwargs: str | None) -> _Block:
            return _Block(
                zone=zone,
                chapter=ctx["chapter"],
                chapter_title=ctx["chapter_title"],
                section=ctx["section"],
                section_title=ctx["section_title"],
                subsection=ctx["subsection"],
                subsection_title=ctx["subsection_title"],
                parent_article=ctx["parent_article"] if zone == "body" else None,
                **kwargs,
            )

        while index < len(lines):
            line = lines[index]
            text = line.text
            index += 1

            if pending_title:
                is_heading = bool(
                    PASAL_RE.match(text)
                    or BAB_RE.match(text)
                    or BAGIAN_RE.match(text)
                    or PARAGRAF_RE.match(text)
                )
                existing = ctx[pending_title] or ""
                looks_like_title = (
                    not is_heading
                    and not AYAT_RE.match(text)
                    and not DIKTUM_RE.match(text)
                    and len(text) <= 120
                    and not text.endswith((";", ":"))
                    and len(existing.split()) + len(text.split()) <= 24
                )
                if looks_like_title:
                    combined = f"{existing} {text}".strip()
                    ctx[pending_title] = smart_title(combined) if combined.isupper() else combined
                    current.chapter_title = ctx["chapter_title"]
                    current.section_title = ctx["section_title"]
                    current.subsection_title = ctx["subsection_title"]
                    # Titles may wrap over several lines; keep collecting until the next
                    # heading, unless a BAB title is followed by non-uppercase body text.
                    next_text = lines[index].text if index < len(lines) else ""
                    if (
                        not next_text
                        or _is_heading(next_text)
                        or (pending_title == "chapter_title" and not next_text.isupper())
                    ):
                        pending_title = None
                    continue
                pending_title = None

            if PENJELASAN_RE.match(text) and zone in {"body", "closing", "preamble"}:
                flush()
                zone = "elucidation"
                host_number, host_block, amended_law = None, None, None
                for key in ctx:
                    ctx[key] = None
                current = new_block(label="Penjelasan")
                # Skip the repeated title block ("ATAS PERATURAN ... TENTANG ...").
                while index < len(lines) and not ROMAN_SECTION_RE.match(lines[index].text) and not PASAL_RE.match(lines[index].text):
                    if len(lines[index].text) > 0 and not lines[index].text.isupper():
                        break
                    index += 1
                continue

            if LAMPIRAN_RE.match(text) and _mostly_upper(text) and zone != "attachment":
                flush()
                zone = "attachment"
                for key in ctx:
                    ctx[key] = None
                current = new_block(label="Lampiran")
                current.lines.append(line)
                continue

            if zone in {"body", "preamble"} and CLOSING_RE.match(text):
                flush()
                zone = "closing"
                current = new_block(label="Penutup")
                current.lines.append(line)
                continue

            bab = BAB_RE.match(text)
            if bab and zone in {"preamble", "body", "attachment"}:
                flush()
                if zone == "preamble":
                    zone = "body"
                ctx["chapter"] = f"BAB {bab.group(1)}"
                ctx["chapter_title"] = smart_title(bab.group(2).strip()) or None
                ctx["section"] = ctx["section_title"] = None
                ctx["subsection"] = ctx["subsection_title"] = None
                current = new_block()
                if not ctx["chapter_title"]:
                    pending_title = "chapter_title"
                continue

            bagian = BAGIAN_RE.match(text)
            if bagian and zone in {"body", "attachment"}:
                flush()
                ctx["section"] = f"Bagian {bagian.group(1).title()}"
                ctx["section_title"] = None
                ctx["subsection"] = ctx["subsection_title"] = None
                current = new_block()
                pending_title = "section_title"
                continue

            paragraf = PARAGRAF_RE.match(text)
            if paragraf and zone in {"body", "attachment"}:
                flush()
                ctx["subsection"] = f"Paragraf {paragraf.group(1)}"
                ctx["subsection_title"] = None
                current = new_block()
                pending_title = "subsection_title"
                continue

            roman = ROMAN_SECTION_RE.match(text)
            if roman and zone in {"preamble", "body", "elucidation", "attachment"} and not PASAL_RE.match(text):
                flush()
                if zone == "preamble":
                    zone = "body"
                ctx["chapter"] = f"{roman.group(1)}."
                ctx["chapter_title"] = smart_title(roman.group(2).strip())
                ctx["section"] = ctx["section_title"] = None
                current = new_block()
                continue

            pasal = PASAL_RE.match(text)
            if pasal and zone in {"preamble", "body", "elucidation"}:
                number = pasal.group(1)
                if zone == "preamble":
                    zone = "body"
                lead_in = _take_instruction_lead_in(current) if zone == "body" else []
                is_host = not lead_in and (host_number is None or _is_successor(host_number, number))
                if not is_host and amended_law is None and host_block is not None:
                    amended_law = _amended_law(host_block)
                flush()
                current = new_block(article=f"Pasal {number}")
                if is_host:
                    host_number, host_block, amended_law = number, current, None
                    current.parent_article = None
                else:
                    current.parent_article = f"Pasal {host_number}" if host_number else None
                    current.amended_law = amended_law
                current.lines.extend(lead_in)
                continue

            diktum = DIKTUM_RE.match(text)
            if diktum and zone in {"preamble", "body"}:
                flush()
                zone = "body"
                current = new_block(article=f"Diktum {diktum.group(1).title()}")
                rest = diktum.group(2).strip()
                if rest:
                    current.lines.append(_Line(rest, line.file_index, line.page))
                continue

            if current.lines and current.lines[-1].file_index != line.file_index:
                flush()
                current = new_block(article=current.article, label=current.label)
            current.lines.append(line)

        flush()
        return [block for block in blocks if self._has_substance(block)]

    def _segment_plain(self, lines: list[_Line]) -> list[_Block]:
        """Documents without legal structure: one block per file, split later by size."""
        blocks: list[_Block] = []
        current: _Block | None = None
        for line in lines:
            if current is None or (current.lines and current.lines[-1].file_index != line.file_index):
                if current is not None and current.lines:
                    blocks.append(current)
                current = _Block(zone="text")
            markdown = re.match(r"^#{1,4}\s+(.+)$", line.text)
            if markdown:
                if current.lines:
                    blocks.append(current)
                current = _Block(zone="text", chapter=markdown.group(1).strip())
                continue
            current.lines.append(line)
        if current is not None and current.lines:
            blocks.append(current)
        return blocks

    @staticmethod
    def _has_substance(block: _Block) -> bool:
        meaningful = [
            line.text
            for line in block.lines
            if not CUKUP_JELAS_RE.match(line.text) and not ELUCIDATION_SUBHEAD_RE.match(line.text)
        ]
        joined = " ".join(meaningful).strip(" .")
        if block.zone == "elucidation":
            return len(joined) >= 25
        return len(joined) >= 3

    def _merge_small_blocks(self, blocks: list[_Block]) -> list[_Block]:
        """Merge tiny consecutive articles in the same chapter (e.g. one-line Pasal)."""
        merged: list[_Block] = []
        for block in blocks:
            previous = merged[-1] if merged else None
            if (
                previous is not None
                and previous.zone == block.zone
                and block.zone in {"body", "elucidation"}
                and previous.chapter == block.chapter
                and previous.section == block.section
                and previous.parent_article == block.parent_article
                and previous.amended_law == block.amended_law
                and previous.article
                and block.article
                and previous.article.split()[0] == block.article.split()[0]
                and previous.lines
                and block.lines
                and previous.lines[-1].file_index == block.lines[0].file_index
                and (previous.token_count() < self.min_tokens or block.token_count() < self.min_tokens)
                and previous.token_count() + block.token_count() <= self.target_tokens
            ):
                previous.lines.append(_Line(block.article, block.lines[0].file_index, block.lines[0].page))
                previous.lines.extend(block.lines)
                previous.article_end = block.article
                continue
            merged.append(block)
        return merged

    # -- block -> chunks ----------------------------------------------------------------

    def _block_to_chunks(self, block: _Block, doc_label: str) -> list[ChunkDraft]:
        lines = block.lines
        if block.zone == "elucidation":
            lines = _drop_orphan_subheadings([line for line in lines if not CUKUP_JELAS_RE.match(line.text)])
        segments = _reflow(lines)
        if not segments:
            return []
        if block.zone == "closing" and sum(estimate_tokens(s.text) for s in segments) < 25:
            return []
        units = _group_units(segments)
        packed = self._pack(units)

        drafts: list[ChunkDraft] = []
        total = len(packed)
        for position, piece in enumerate(packed):
            text = "\n".join(segment.text for segment in piece).strip()
            if not text:
                continue
            paragraph = _paragraph_range(piece) if block.zone in {"body", "elucidation"} else None
            clause = None
            if total > 1 and not paragraph and block.zone in {"body", "elucidation", "attachment"}:
                clause = _clause_range(piece)
            # Page 0 means "unknown" (DOCX/HTML); never cite a page we do not know.
            pages = [segment.page for segment in piece if segment.page > 0]
            chunk_type = {
                "preamble": "preamble",
                "body": "body",
                "closing": "closing",
                "elucidation": "elucidation",
                "attachment": "attachment",
                "text": "text",
            }[block.zone]
            hierarchy_parts = _hierarchy_parts(block)
            location = block.article or block.label
            if block.zone == "preamble":
                location = _preamble_label(piece)
            if location and block.article_end and block.article_end != block.article:
                location = f"{block.article}–{block.article_end.replace('Pasal ', '').replace('Diktum ', '')}"
            if location and total > 1 and position > 0 and block.article:
                location = f"{location} (lanjutan)"
            if paragraph:
                location = f"{location} ayat {paragraph}" if location else f"ayat {paragraph}"
            elif clause:
                location = f"{location} {clause}" if location else clause
            if block.zone == "elucidation":
                hierarchy_parts.insert(0, "Penjelasan")
            heading_parts = [doc_label] if doc_label else []
            heading_parts.extend(hierarchy_parts)
            if location:
                heading_parts.append(location)
            drafts.append(
                ChunkDraft(
                    index=0,
                    chunk_type=chunk_type,
                    heading=" › ".join(part for part in heading_parts if part),
                    text=text,
                    token_count=estimate_tokens(text),
                    page_start=min(pages) if pages else None,
                    page_end=max(pages) if pages else None,
                    file_index=piece[0].file_index,
                    chapter=block.chapter,
                    chapter_title=block.chapter_title,
                    section=block.section,
                    section_title=block.section_title,
                    subsection=block.subsection,
                    article=block.article,
                    article_end=block.article_end,
                    paragraph=paragraph,
                    clause=clause,
                    hierarchy=" › ".join(hierarchy_parts + ([block.article] if block.article else [])) or None,
                )
            )
        return drafts

    def _pack(self, units: list[list["_Segment"]]) -> list[list["_Segment"]]:
        """Greedily pack units up to the target size; split oversized units."""
        pieces: list[list[_Segment]] = []
        current: list[_Segment] = []
        current_tokens = 0
        for unit in units:
            unit_tokens = sum(estimate_tokens(segment.text) for segment in unit)
            if unit_tokens > self.max_tokens:
                if current:
                    pieces.append(current)
                    current, current_tokens = [], 0
                pieces.extend(self._split_unit(unit))
                continue
            if current and current_tokens + unit_tokens > self.target_tokens:
                pieces.append(current)
                current, current_tokens = [], 0
            current.extend(unit)
            current_tokens += unit_tokens
        if current:
            pieces.append(current)
        # Avoid a tiny trailing piece: fold it into the previous one when it still fits.
        if len(pieces) >= 2:
            last_tokens = sum(estimate_tokens(s.text) for s in pieces[-1])
            prev_tokens = sum(estimate_tokens(s.text) for s in pieces[-2])
            if last_tokens < self.min_tokens and last_tokens + prev_tokens <= self.max_tokens:
                pieces[-2].extend(pieces.pop())
        return pieces

    def _split_unit(self, unit: list["_Segment"]) -> list[list["_Segment"]]:
        pieces: list[list[_Segment]] = []
        current: list[_Segment] = []
        current_tokens = 0
        for segment in unit:
            tokens = estimate_tokens(segment.text)
            if tokens > self.max_tokens:
                if current:
                    pieces.append(current)
                    current, current_tokens = [], 0
                for window in self._split_long_text(segment.text):
                    pieces.append([_Segment(window, segment.file_index, segment.page, segment.part)])
                continue
            if current and current_tokens + tokens > self.target_tokens:
                pieces.append(current)
                current, current_tokens = [], 0
            current.append(segment)
            current_tokens += tokens
        if current:
            pieces.append(current)
        return pieces

    def _split_long_text(self, text: str) -> list[str]:
        sentences = re.split(r"(?<=[.;:])\s+(?=[A-Z(\d])", text)
        windows: list[str] = []
        current = ""
        for sentence in sentences:
            candidate = f"{current} {sentence}".strip()
            if current and estimate_tokens(candidate) > self.target_tokens:
                windows.append(current)
                current = sentence
            else:
                current = candidate
        if current:
            windows.append(current)
        result: list[str] = []
        for window in windows:
            if estimate_tokens(window) <= self.max_tokens:
                result.append(window)
                continue
            # Last resort: fixed token windows with overlap.
            words = window.split(" ")
            step_words = max(1, int(self.target_tokens * 3.8 / 6.5))
            overlap_words = int(self.overlap_tokens * 3.8 / 6.5)
            start = 0
            while start < len(words):
                end = min(len(words), start + step_words)
                result.append(" ".join(words[start:end]))
                if end == len(words):
                    break
                start = max(start + 1, end - overlap_words)
        return result


# ---------------------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------------------


@dataclass
class _Segment:
    text: str
    file_index: int
    page: int
    part: str | None = None


_PREAMBLE_PARTS = (
    (re.compile(r"^Menimbang\b"), "Menimbang"),
    (re.compile(r"^Mengingat\b"), "Mengingat"),
    (re.compile(r"^(?:MEMUTUSKAN|Menetapkan)\b"), "Menetapkan"),
)


def _preamble_label(piece: list[_Segment]) -> str:
    parts: list[str] = []
    for segment in piece:
        if segment.part and segment.part not in parts:
            parts.append(segment.part)
    if not parts:
        return "Pembukaan"
    return "Pembukaan (" + ", ".join(parts) + ")"


def _edge_key(line: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\d+", "", line)).strip().lower()


def _mostly_upper(text: str) -> bool:
    letters = [char for char in text if char.isalpha()]
    if not letters:
        return False
    return sum(char.isupper() for char in letters) / len(letters) >= 0.6


def _is_heading(text: str) -> bool:
    return bool(
        PASAL_RE.match(text) or BAB_RE.match(text) or BAGIAN_RE.match(text) or PARAGRAF_RE.match(text)
    )


_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}


def _roman_to_int(value: str) -> int | None:
    if not value or any(char not in _ROMAN_VALUES for char in value):
        return None
    total = 0
    for index, char in enumerate(value):
        current = _ROMAN_VALUES[char]
        following = _ROMAN_VALUES[value[index + 1]] if index + 1 < len(value) else 0
        total += -current if current < following else current
    return total


def _is_successor(previous: str, current: str) -> bool:
    """True when ``current`` is the next top-level article after ``previous``."""
    if previous.isdigit() and current.isdigit():
        return int(current) == int(previous) + 1
    previous_roman, current_roman = _roman_to_int(previous), _roman_to_int(current)
    if previous_roman is not None and current_roman is not None:
        return current_roman == previous_roman + 1
    return False


def _amended_law(host: _Block) -> str | None:
    """The regulation a host article amends ("Beberapa ketentuan dalam UU 6/1983 ... diubah")."""
    from backend.ingestion.legal_metadata import find_regulation_refs

    intro = " ".join(line.text for line in host.lines[:12])
    match = re.search(r"ketentuan\s+dalam\s+(.{10,400}?)\s+(?:diubah|dihapus|ditambah)", intro, re.I)
    if not match:
        return None
    refs = find_regulation_refs(match.group(1), include_aliases=False)
    return refs[0].label if refs else None


def _take_instruction_lead_in(block: _Block) -> list[_Line]:
    """Move an amendment instruction ("2. Di antara Pasal 134 dan Pasal 135 disisipkan
    ... sebagai berikut:") from the end of the previous block to the inserted Pasal."""
    for position in range(len(block.lines) - 1, max(-1, len(block.lines) - 6), -1):
        if INSTRUCTION_RE.match(block.lines[position].text):
            tail = " ".join(line.text for line in block.lines[position:])
            if tail.rstrip().endswith(":"):
                lead = block.lines[position:]
                del block.lines[position:]
                return lead
            break
    return []


def _reflow(lines: list[_Line]) -> list[_Segment]:
    """Join hard-wrapped PDF lines into logical lines (sentences, ayat, list items)."""
    segments: list[_Segment] = []
    part: str | None = None
    for line in lines:
        text = line.text
        for pattern, name in _PREAMBLE_PARTS:
            if pattern.match(text):
                part = name
        if not segments:
            segments.append(_Segment(text, line.file_index, line.page, part))
            continue
        previous = segments[-1]
        starts_new = bool(_NEW_SEGMENT_RE.match(text)) or _is_heading(text)
        ends_sentence = previous.text.endswith((".", ":", ";"))
        if starts_new or (ends_sentence and text[:1].isupper() and not previous.text.endswith(",")):
            segments.append(_Segment(text, line.file_index, line.page, part))
        else:
            joiner = "" if previous.text.endswith("-") and text[:1].islower() else " "
            previous.text = f"{previous.text}{joiner}{text}"
    return segments


def _group_units(segments: list[_Segment]) -> list[list[_Segment]]:
    """Group logical lines into ayat-level units (or top-level numbered items)."""
    has_ayat = any(AYAT_RE.match(segment.text) for segment in segments)
    units: list[list[_Segment]] = []
    for segment in segments:
        text = segment.text
        if has_ayat:
            boundary = bool(AYAT_RE.match(text)) or bool(ELUCIDATION_SUBHEAD_RE.match(text) and text.startswith("Ayat"))
        else:
            boundary = bool(ANGKA_RE.match(text)) or bool(ELUCIDATION_SUBHEAD_RE.match(text))
        if not units or boundary:
            units.append([segment])
        else:
            units[-1].append(segment)
    return units


def _paragraph_range(piece: list[_Segment]) -> str | None:
    numbers = [match.group(1) for segment in piece if (match := AYAT_RE.match(segment.text))]
    if not numbers:
        return None
    if len(numbers) == 1:
        return f"({numbers[0]})"
    return f"({numbers[0]})–({numbers[-1]})"


def _clause_range(piece: list[_Segment]) -> str | None:
    numbers = [match.group(1) for segment in piece if (match := ANGKA_RE.match(segment.text))]
    if numbers:
        if len(numbers) == 1 or int(numbers[-1]) <= int(numbers[0]):
            return f"angka {numbers[0]}"
        return f"angka {numbers[0]}–{numbers[-1]}"
    letters = [match.group(1) for segment in piece if (match := HURUF_RE.match(segment.text))]
    if letters:
        if len(letters) == 1 or letters[-1] <= letters[0]:
            return f"huruf {letters[0]}"
        return f"huruf {letters[0]}–{letters[-1]}"
    return None


def _drop_orphan_subheadings(lines: list[_Line]) -> list[_Line]:
    """Remove elucidation sub-headings ("Ayat (1)", "Huruf a") whose text was only
    "Cukup jelas." - i.e. a sub-heading directly followed by another or by the end."""
    result = list(lines)
    changed = True
    while changed:
        changed = False
        for position, line in enumerate(result):
            if not ELUCIDATION_SUBHEAD_RE.match(line.text):
                continue
            following = result[position + 1].text if position + 1 < len(result) else None
            if following is None or ELUCIDATION_SUBHEAD_RE.match(following) or PASAL_RE.match(following):
                del result[position]
                changed = True
                break
    return result


def _hierarchy_parts(block: _Block) -> list[str]:
    parts: list[str] = []
    if block.chapter:
        parts.append(f"{block.chapter} {block.chapter_title}".strip() if block.chapter_title else block.chapter)
    if block.section:
        parts.append(f"{block.section} {block.section_title}".strip() if block.section_title else block.section)
    if block.subsection:
        parts.append(
            f"{block.subsection} {block.subsection_title}".strip() if block.subsection_title else block.subsection
        )
    if block.parent_article:
        parent = block.parent_article
        if block.amended_law:
            parent = f"{parent} (mengubah {block.amended_law})"
        parts.append(parent)
    return parts
