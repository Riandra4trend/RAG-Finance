"""Deterministic extraction of Indonesian regulatory metadata.

Everything here is regex/rule based on purpose: regulation numbers, dates and
revocation clauses follow rigid drafting conventions (UU 12/2011, Lampiran II), so a
parser is cheaper, faster and more predictable than an LLM - and never invents a
regulation number.
"""

import re
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, datetime

from backend.ingestion.text import INDONESIAN_MONTHS, collapse_whitespace

# ---------------------------------------------------------------------------------------
# Regulation types
# ---------------------------------------------------------------------------------------

# Long names are matched longest-first so "Peraturan Pemerintah Pengganti Undang-Undang"
# wins over "Peraturan Pemerintah".
TYPE_NAMES: dict[str, str] = {
    "peraturan pemerintah pengganti undang-undang": "PERPU",
    "peraturan pemerintah pengganti undang undang": "PERPU",
    "undang-undang dasar": "UUD",
    "undang-undang": "UU",
    "undang undang": "UU",
    "peraturan pemerintah": "PP",
    "peraturan presiden": "PERPRES",
    "keputusan presiden": "KEPPRES",
    "instruksi presiden": "INPRES",
    "peraturan otoritas jasa keuangan": "POJK",
    "surat edaran otoritas jasa keuangan": "SEOJK",
    "peraturan anggota dewan komisioner otoritas jasa keuangan": "PADK",
    "peraturan anggota dewan komisioner": "PADK",
    "peraturan dewan komisioner": "PDK",
    "peraturan bank indonesia": "PBI",
    "peraturan anggota dewan gubernur": "PADG",
    "peraturan dewan gubernur": "PDG",
    "surat edaran bank indonesia": "SEBI",
    "peraturan menteri keuangan": "PMK",
    "keputusan menteri keuangan": "KMK",
    "peraturan direktur jenderal pajak": "PER-DJP",
    "surat edaran direktur jenderal pajak": "SE-DJP",
    "keputusan direktur jenderal pajak": "KEP-DJP",
    "instruksi direktur jenderal pajak": "INS-DJP",
    "peraturan ketua badan pengawas pasar modal dan lembaga keuangan": "BAPEPAM",
    "keputusan ketua badan pengawas pasar modal dan lembaga keuangan": "BAPEPAM",
    "peraturan ketua badan pengawas pasar modal": "BAPEPAM",
    "keputusan ketua badan pengawas pasar modal": "BAPEPAM",
}

TYPE_ABBREVIATIONS: dict[str, str] = {
    "uu": "UU",
    "perpu": "PERPU",
    "perppu": "PERPU",
    "pp": "PP",
    "perpres": "PERPRES",
    "keppres": "KEPPRES",
    "inpres": "INPRES",
    "pojk": "POJK",
    "seojk": "SEOJK",
    "se ojk": "SEOJK",
    "padk": "PADK",
    "pdk": "PDK",
    "pbi": "PBI",
    "padg": "PADG",
    "pdg": "PDG",
    "sebi": "SEBI",
    "se bi": "SEBI",
    "pmk": "PMK",
    "kmk": "KMK",
}

TYPE_LABELS: dict[str, str] = {
    "UUD": "Undang-Undang Dasar",
    "UU": "Undang-Undang",
    "PERPU": "Peraturan Pemerintah Pengganti Undang-Undang",
    "PP": "Peraturan Pemerintah",
    "PERPRES": "Peraturan Presiden",
    "KEPPRES": "Keputusan Presiden",
    "INPRES": "Instruksi Presiden",
    "POJK": "Peraturan Otoritas Jasa Keuangan",
    "SEOJK": "Surat Edaran Otoritas Jasa Keuangan",
    "PADK": "Peraturan Anggota Dewan Komisioner OJK",
    "PDK": "Peraturan Dewan Komisioner OJK",
    "PBI": "Peraturan Bank Indonesia",
    "PADG": "Peraturan Anggota Dewan Gubernur",
    "PDG": "Peraturan Dewan Gubernur",
    "SEBI": "Surat Edaran Bank Indonesia",
    "PMK": "Peraturan Menteri Keuangan",
    "KMK": "Keputusan Menteri Keuangan",
    "PER-DJP": "Peraturan Direktur Jenderal Pajak",
    "SE-DJP": "Surat Edaran Direktur Jenderal Pajak",
    "KEP-DJP": "Keputusan Direktur Jenderal Pajak",
    "INS-DJP": "Instruksi Direktur Jenderal Pajak",
    "BAPEPAM": "Peraturan/Keputusan Ketua Bapepam-LK",
}

TYPE_ISSUERS: dict[str, str] = {
    "UUD": "MPR",
    "UU": "DPR RI & Presiden",
    "PERPU": "Presiden RI",
    "PP": "Presiden RI",
    "PERPRES": "Presiden RI",
    "KEPPRES": "Presiden RI",
    "INPRES": "Presiden RI",
    "POJK": "Otoritas Jasa Keuangan",
    "SEOJK": "Otoritas Jasa Keuangan",
    "PADK": "Otoritas Jasa Keuangan",
    "PDK": "Otoritas Jasa Keuangan",
    "PBI": "Bank Indonesia",
    "PADG": "Bank Indonesia",
    "PDG": "Bank Indonesia",
    "SEBI": "Bank Indonesia",
    "PMK": "Kementerian Keuangan",
    "KMK": "Kementerian Keuangan",
    "PER-DJP": "Direktorat Jenderal Pajak",
    "SE-DJP": "Direktorat Jenderal Pajak",
    "KEP-DJP": "Direktorat Jenderal Pajak",
    "INS-DJP": "Direktorat Jenderal Pajak",
    "BAPEPAM": "Bapepam-LK",
}

# Well-known laws referred to by nickname.
LAW_ALIASES: dict[str, tuple[str, str, int]] = {
    "harmonisasi peraturan perpajakan": ("UU", "7", 2021),
    "hpp": ("UU", "7", 2021),
    "p2sk": ("UU", "4", 2023),
    "ppsk": ("UU", "4", 2023),
    "pengembangan dan penguatan sektor keuangan": ("UU", "4", 2023),
    "cipta kerja": ("UU", "6", 2023),
    "kup": ("UU", "6", 1983),
    "ketentuan umum dan tata cara perpajakan": ("UU", "6", 1983),
    "pph": ("UU", "7", 1983),
    "pajak penghasilan": ("UU", "7", 1983),
    "ppn": ("UU", "8", 1983),
    "ojk": ("UU", "21", 2011),
    "otoritas jasa keuangan": ("UU", "21", 2011),
    "bank indonesia": ("UU", "23", 1999),
    "perbankan syariah": ("UU", "21", 2008),
    "perbankan": ("UU", "7", 1992),
    "pasar modal": ("UU", "8", 1995),
    "perasuransian": ("UU", "40", 2014),
    "bea meterai": ("UU", "10", 2020),
    "hkpd": ("UU", "1", 2022),
    "pbb": ("UU", "12", 1985),
    "pdp": ("UU", "27", 2022),
    "pelindungan data pribadi": ("UU", "27", 2022),
}
# Aliases that are unambiguous even without a leading "UU".
_STANDALONE_ALIASES = {
    "harmonisasi peraturan perpajakan",
    "hpp",
    "p2sk",
    "ppsk",
    "pengembangan dan penguatan sektor keuangan",
    "cipta kerja",
}


def normalize_type(raw: str) -> str | None:
    key = collapse_whitespace(raw).lower().rstrip(".")
    key = key.replace(" republik indonesia", "")
    if key in TYPE_NAMES:
        return TYPE_NAMES[key]
    if key in TYPE_ABBREVIATIONS:
        return TYPE_ABBREVIATIONS[key]
    for name in sorted(TYPE_NAMES, key=len, reverse=True):
        if key.startswith(name):
            return TYPE_NAMES[name]
    return None


def normalize_number(raw: str) -> str:
    """'028' -> '28', '22/023' -> '22/23'; keeps alphanumeric suffixes like 'DKMP'."""
    parts = re.split(r"(\d+)", raw.strip().upper().replace(" ", ""))
    return "".join(str(int(part)) if part.isdigit() else part for part in parts)


@dataclass(frozen=True)
class RegulationRef:
    doc_type: str
    number: str
    year: int | None
    raw: str = field(default="", compare=False)
    start: int = field(default=-1, compare=False)
    end: int = field(default=-1, compare=False)

    @property
    def key(self) -> str:
        return make_regulation_key(self.doc_type, self.number, self.year)

    @property
    def label(self) -> str:
        if self.doc_type in {"PER-DJP", "SE-DJP", "KEP-DJP", "INS-DJP"}:
            prefix = self.doc_type.split("-")[0]
            return f"{prefix}-{self.number}/PJ/{self.year}" if self.year else self.raw
        if self.year is not None and "/" not in self.number:
            return f"{self.doc_type} {self.number} Tahun {self.year}"
        if self.year is not None:
            return f"{self.doc_type} {self.number}/{self.year}"
        return f"{self.doc_type} {self.number}"


def make_regulation_key(doc_type: str, number: str, year: int | None) -> str:
    return f"{doc_type.upper()}:{normalize_number(number)}:{year or ''}"


_LONG_TYPES = sorted(TYPE_NAMES, key=len, reverse=True)
_TYPE_ALT = "|".join(
    [re.escape(name).replace(r"\ ", r"\s+").replace(r"\-", r"[-\s]") for name in _LONG_TYPES]
    + [r"UU", r"Perppu", r"Perpu", r"PP", r"Perpres", r"Keppres", r"Inpres", r"POJK",
       r"SE\s?OJK", r"PADK", r"PDK", r"PBI", r"PADG", r"PDG", r"SE\s?BI", r"PMK", r"KMK"]
)
_NUMBER_WORD = r"(?:Nomor|Nomer|No\.?|Nr\.?)"

_TYPED_REF = re.compile(
    rf"(?<![/\w.])(?P<type>{_TYPE_ALT})(?:\s+Republik\s+Indonesia)?\s*(?:{_NUMBER_WORD})?\s*[:.]?\s*"
    r"(?P<body>"
    r"\d+(?:/\d+)?/[A-Z]+(?:\.\d+)?(?:/[A-Z0-9.]+)?/\d{4}"  # 11/POJK.03/2016, 22/23/PBI/2020
    r"|\d+\s+Tahun\s+\d{4}"  # 11 Tahun 2026
    r"|\d+/\d+/[A-Z]{2,}(?:/\d{4})?"  # SEBI 15/28/DKMP
    r"|\d+/\d{4}"  # 11/2016
    r")",
    re.IGNORECASE,
)
_BAPEPAM_REF = re.compile(
    r"\b(?:Keputusan\s+Ketua\s+Bapepam(?:-LK)?\s+(?:Nomor\s*:?\s*)?)?KEP\s*-\s*(?P<num>\d+)\s*/\s*(?P<unit>PM|BL)(?:/\d+)?\s*/\s*(?P<year>\d{4})\b",
    re.IGNORECASE,
)
_DJP_REF = re.compile(
    r"\b(?P<kind>PER|SE|KEP|INS)\s*-\s*(?P<num>\d+)\s*/\s*PJ(?:\.\d+)?(?:\s*/\s*PJ\.\d+)?\s*/\s*(?P<year>\d{4})\b",
    re.IGNORECASE,
)
# A letter or decimal suffix is part of the number: 10A/KMK.06/1978 and 206.1/PMK.01/2014 are
# regulations of their own, not KMK 10/1978 or PMK 1/2014.
_BARE_OJK_REF = re.compile(
    r"(?<!\d\.)\b(?P<num>\d+(?:[A-Z]|\.\d+)?)/(?P<type>POJK|SEOJK|PADK|PMK|KMK)\.\d+/(?P<year>\d{4})\b",
    re.IGNORECASE,
)
_ERRATUM = re.compile(r"\s*ralat", re.IGNORECASE)
_BARE_BI_REF = re.compile(
    r"\b(?P<num>\d+/\d+)/(?P<type>PBI|PADG|PDG)/(?P<year>\d{4})\b",
    re.IGNORECASE,
)
_ALIAS_REF = re.compile(
    r"\b(?P<uu>UU|Undang[-\s]Undang)?\s*(?P<alias>"
    + "|".join(re.escape(alias) for alias in sorted(LAW_ALIASES, key=len, reverse=True))
    + r")\b",
    re.IGNORECASE,
)


def _parse_body(doc_type: str, body: str) -> tuple[str, int | None] | None:
    body = collapse_whitespace(body)
    match = re.fullmatch(r"(\d+)\s+Tahun\s+(\d{4})", body, re.IGNORECASE)
    if match:
        return match.group(1), int(match.group(2))
    match = re.fullmatch(r"(\d+(?:/\d+)?)/[A-Z]+(?:\.\d+)?(?:/[A-Z0-9.]+)?/(\d{4})", body, re.I)
    if match:
        number = match.group(1)
        if doc_type in {"POJK", "SEOJK", "PADK", "PMK", "KMK"} and "/" in number:
            number = number.split("/")[0]
        return number, int(match.group(2))
    match = re.fullmatch(r"(\d+/\d+/[A-Z]{2,})(?:/(\d{4}))?", body, re.IGNORECASE)
    if match:
        year = int(match.group(2)) if match.group(2) else bi_volume_year(match.group(1))
        return match.group(1), year
    match = re.fullmatch(r"(\d+)/(\d{4})", body)
    if match:
        return match.group(1), int(match.group(2))
    return None


def bi_volume_year(number: str) -> int | None:
    """Bank Indonesia numbers start with a volume that encodes the year: volume 1 = 1999
    (e.g. SEBI 15/28/DKMP and PBI 15/12/PBI/2013 are both from 2013)."""
    head = number.split("/", 1)[0]
    if head.isdigit() and 1 <= int(head) <= 40:
        return 1998 + int(head)
    return None


def find_regulation_refs(text: str, *, include_aliases: bool = True) -> list[RegulationRef]:
    """Find regulation references in free text (documents, queries or answers)."""
    found: list[RegulationRef] = []
    taken: list[tuple[int, int]] = []

    def overlaps(start: int, end: int) -> bool:
        return any(start < t_end and end > t_start for t_start, t_end in taken)

    def add(ref: RegulationRef) -> None:
        if not overlaps(ref.start, ref.end):
            found.append(ref)
            taken.append((ref.start, ref.end))

    for match in _BAPEPAM_REF.finditer(text):
        add(
            RegulationRef(
                doc_type="BAPEPAM",
                number=f"KEP-{normalize_number(match.group('num'))}/{match.group('unit').upper()}",
                year=int(match.group("year")),
                raw=match.group(0),
                start=match.start(),
                end=match.end(),
            )
        )

    for pattern in (_BARE_OJK_REF, _BARE_BI_REF):
        for match in pattern.finditer(text):
            add(
                RegulationRef(
                    doc_type=match.group("type").upper(),
                    number=normalize_number(match.group("num")),
                    year=int(match.group("year")),
                    raw=match.group(0),
                    start=match.start(),
                    end=match.end(),
                )
            )

    for match in _DJP_REF.finditer(text):
        kind = match.group("kind").upper()
        add(
            RegulationRef(
                doc_type=f"{kind}-DJP",
                number=normalize_number(match.group("num")),
                year=int(match.group("year")),
                raw=match.group(0),
                start=match.start(),
                end=match.end(),
            )
        )

    for match in _TYPED_REF.finditer(text):
        doc_type = normalize_type(match.group("type"))
        if doc_type is None:
            continue
        parsed = _parse_body(doc_type, match.group("body"))
        if parsed is None:
            continue
        number, year = parsed
        if year is not None and not 1945 <= year <= 2100:
            continue
        add(
            RegulationRef(
                doc_type=doc_type,
                number=normalize_number(number),
                year=year,
                raw=collapse_whitespace(match.group(0)),
                start=match.start(),
                end=match.end(),
            )
        )

    if include_aliases:
        for match in _ALIAS_REF.finditer(text):
            alias = collapse_whitespace(match.group("alias")).lower()
            if not match.group("uu") and alias not in _STANDALONE_ALIASES:
                continue
            doc_type, number, year = LAW_ALIASES[alias]
            add(
                RegulationRef(
                    doc_type=doc_type,
                    number=number,
                    year=year,
                    raw=collapse_whitespace(match.group(0)),
                    start=match.start(),
                    end=match.end(),
                )
            )

    found.sort(key=lambda ref: ref.start)
    unique: dict[str, RegulationRef] = {}
    for ref in found:
        unique.setdefault(ref.key, ref)
    return list(unique.values())


def tidy_number_text(value: str) -> str:
    """'19 /POJK.04/2020' -> '19/POJK.04/2020', 'KEP- 39/PM/2003' -> 'KEP-39/PM/2003'."""
    value = collapse_whitespace(value)
    value = re.sub(r"\s*/\s*", "/", value)
    value = re.sub(r"(?<=[A-Za-z])\s*-\s*(?=\d)", "-", value)
    return value


def is_erratum_number(number_text: str | None) -> bool:
    """An erratum's number ("Ralat233/KMK.05/1980") names the regulation it corrects, whose
    identity the erratum must not take."""
    return bool(number_text and _ERRATUM.match(number_text))


def parse_identity(number_text: str | None, type_hint: str | None = None) -> RegulationRef | None:
    """Parse a source-provided regulation number, e.g. ``"PADG Nomor 28 Tahun 2026"`` or
    ``"11 Tahun 2026"`` with ``type_hint="Peraturan OJK"``."""
    if not number_text or is_erratum_number(number_text):
        return None
    text = tidy_number_text(number_text)
    refs = find_regulation_refs(text, include_aliases=False)
    if refs:
        return refs[0]
    doc_type = normalize_type(type_hint) if type_hint else None
    if doc_type is None and type_hint:
        doc_type = SOURCE_TYPE_HINTS.get(collapse_whitespace(type_hint).lower())
    if doc_type is None:
        return None
    body = re.sub(rf"^(?:{_TYPE_ALT})\s*", "", text, flags=re.IGNORECASE)
    body = re.sub(rf"^{_NUMBER_WORD}\s*[:.]?\s*", "", body, flags=re.IGNORECASE)
    parsed = _parse_body(doc_type, body)
    if parsed is None:
        return None
    number, year = parsed
    if doc_type == "PBI" and re.fullmatch(r"\d+/\d+/[A-Z]{2,}", number, re.IGNORECASE) and not number.upper().endswith("/PBI"):
        doc_type = "SEBI"
    return RegulationRef(doc_type, normalize_number(number), year, raw=text)


# Labels used by source websites for regulation types.
SOURCE_TYPE_HINTS: dict[str, str] = {
    "peraturan ojk": "POJK",
    "surat edaran ojk": "SEOJK",
    "peraturan adk": "PADK",
    "peraturan bank indonesia": "PBI",
    "ppbi": "PBI",
    "peraturan anggota dewan gubernur": "PADG",
    "se ekstern bi setelah uu-23": "SEBI",
    "sebi": "SEBI",
    "undang - undang": "UU",
    "undang-undang": "UU",
    "peraturan pemerintah": "PP",
    "peraturan/keputusan mentri": "PMK",
    "peraturan menteri keuangan": "PMK",
    "keputusan menteri keuangan": "KMK",
    "peraturan dirjen pajak": "PER-DJP",
    "keputusan dirjen pajak": "KEP-DJP",
    "instruksi dirjen pajak": "INS-DJP",
    "surat edaran dirjen pajak": "SE-DJP",
    "peraturan presiden": "PERPRES",
    "perpu": "PERPU",
    "peraturan bapepam": "BAPEPAM",
    "klasifikasi bapepam": "BAPEPAM",
    "sk dir": "SK-DIR-BI",
}


# ---------------------------------------------------------------------------------------
# Dates
# ---------------------------------------------------------------------------------------

_TEXT_DATE = re.compile(r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})")


def parse_date(value: str | None, *, day_first: bool = True) -> date | None:
    """Parse the date formats used by BI, OJK, SIKEPO and DJP."""
    if not value:
        return None
    value = value.strip()
    try:
        if re.match(r"^\d{4}-\d{2}-\d{2}", value):
            return datetime.fromisoformat(value[:19].replace("Z", "")).date()
    except ValueError:
        return None
    match = re.fullmatch(r"(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})", value)
    if match:
        first, second, year = (int(group) for group in match.groups())
        day, month = (first, second) if day_first else (second, first)
        try:
            return date(year, month, day)
        except ValueError:
            return None
    match = _TEXT_DATE.search(value)
    if match:
        month = INDONESIAN_MONTHS.get(match.group(2).lower())
        if month:
            try:
                return date(int(match.group(3)), month, int(match.group(1)))
            except ValueError:
                return None
    return None


def add_period(base: date, amount: int, unit: str) -> date:
    unit = unit.lower()
    if unit.startswith("hari"):
        return date.fromordinal(base.toordinal() + amount)
    months = amount * 12 if unit.startswith("tahun") else amount
    month_index = base.month - 1 + months
    year = base.year + month_index // 12
    month = month_index % 12 + 1
    day = min(base.day, monthrange(year, month)[1])
    return date(year, month, day)


# ---------------------------------------------------------------------------------------
# Document-level metadata from text
# ---------------------------------------------------------------------------------------

_SMALL_WORDS = {
    "dan", "atau", "di", "ke", "dari", "yang", "untuk", "atas", "dengan", "pada",
    "dalam", "bagi", "serta", "tentang", "sebagai", "oleh", "terhadap", "melalui",
    "antara", "secara", "kepada", "sehubungan", "dan/atau", "tahun", "nomor",
}
_ACRONYMS = {
    "OJK", "BI", "PPN", "PPH", "PBB", "BPR", "BPRS", "UUS", "BUS", "BUK", "IKNB", "LPS",
    "SLIK", "APU", "PPT", "PPPSPM", "TI", "QRIS", "BNPL", "BMKS", "ITSK", "PVML", "PPDP",
    "EPK", "PADG", "PBI", "POJK", "SEOJK", "PMK", "KMK", "UU", "PP", "NPWP", "SPT", "DJP",
    "BPHTB", "PPNBM", "KUP", "ESG", "DNDF", "JISDOR", "RTGS", "SKNBI", "BI-FAST", "SBN",
    "SBSN", "SUN", "PT", "RUPS", "KPMM", "ATMR", "LCR", "NSFR", "ICAAP", "BMPK", "CKPN",
}


def smart_title(value: str) -> str:
    """Title-case an ALL CAPS regulation title while keeping acronyms and small words."""
    value = collapse_whitespace(value)
    if not value or not value.isupper():
        return value
    words = value.split(" ")
    result: list[str] = []
    for index, word in enumerate(words):
        stripped = re.sub(r"[^\w/-]", "", word)
        if stripped.upper() in _ACRONYMS:
            result.append(word.replace("PPH", "PPh").replace("PPNBM", "PPnBM"))
        elif index > 0 and stripped.lower() in _SMALL_WORDS:
            result.append(word.lower())
        elif re.fullmatch(r"[IVXLC]+", stripped):
            result.append(word)
        else:
            result.append(word[:1].upper() + word[1:].lower())
    return " ".join(result)


@dataclass
class ExtractedMetadata:
    ref: RegulationRef | None = None
    subject: str | None = None
    enactment_date: date | None = None
    promulgation_date: date | None = None
    effective_date: date | None = None
    effective_rule: str | None = None
    is_amendment: bool = False
    amends: list[RegulationRef] = field(default_factory=list)
    revokes: list["Revocation"] = field(default_factory=list)


_HEADER = re.compile(
    rf"(?:SALINAN\s+)?(?:KEMENTERIAN KEUANGAN REPUBLIK INDONESIA\s+)?"
    rf"(?P<type>(?:{_TYPE_ALT}))(?:\s+REPUBLIK\s+INDONESIA)?\s+"
    r"NOMOR\s*:?\s*(?P<number>[A-Z0-9./-]+(?:\s+TAHUN\s+\d{4})?)\s+"
    r"TENTANG\s+(?P<subject>.+?)\s+"
    r"(?:DENGAN\s+RAHMAT|DEWAN\s+KOMISIONER|ANGGOTA\s+DEWAN|GUBERNUR\s+BANK|MENTERI\s+KEUANGAN|"
    r"DIREKTUR\s+JENDERAL|PRESIDEN\s+REPUBLIK|KETUA\s+|Menimbang)",
    re.IGNORECASE | re.DOTALL,
)
_ENACTED = re.compile(
    r"Ditetapkan\s+di\s+[A-Za-z ]+?\s+pada\s+tanggal\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})", re.I
)
_PROMULGATED = re.compile(
    r"Diundangkan\s+di\s+[A-Za-z ]+?\s+pada\s+tanggal\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})", re.I
)
_EFFECTIVE = re.compile(
    r"mulai\s+berlaku\s+(?:pada\s+tanggal|sejak\s+tanggal)\s+"
    r"(?P<what>diundangkan|ditetapkan|\d{1,2}\s+[A-Za-z]+\s+\d{4})",
    re.I,
)
_EFFECTIVE_AFTER = re.compile(
    r"mulai\s+berlaku\s+(?:setelah\s+)?(?P<n>\d+)\s*(?:\([a-z\s]+\))?\s*"
    r"(?P<unit>hari|bulan|tahun)\s+(?:terhitung\s+)?sejak\s+tanggal\s+(?P<base>diundangkan|ditetapkan)",
    re.I,
)
_AMENDMENT_SUBJECT = re.compile(
    r"^perubahan(?:\s+\w+)?\s+atas\s+(?P<target>.+?)(?:\s+tentang\s+|$)", re.IGNORECASE
)
_REVOCATION = re.compile(
    r"(?:dicabut\s+dan\s+dinyatakan\s+tidak\s+berlaku|dinyatakan\s+dicabut\s+dan\s+tidak\s+berlaku)",
    re.IGNORECASE,
)


def extract_metadata(body_text: str) -> ExtractedMetadata:
    """Extract identity, dates and succession links from the regulation body text."""
    result = ExtractedMetadata()
    head = collapse_whitespace(body_text[:4000])
    header = _HEADER.search(head)
    if header:
        doc_type = normalize_type(header.group("type"))
        if doc_type:
            result.ref = parse_identity(header.group("number"), doc_type) or parse_identity(
                f"{header.group('type')} Nomor {header.group('number')}"
            )
        result.subject = smart_title(header.group("subject"))
    else:
        # Only text before "TENTANG"/"Menimbang" names the document itself; anything
        # later (e.g. "Mengingat: Undang-Undang Nomor 8 Tahun 1995") is a citation.
        own_head = re.split(
            r"\bTENTANG\b|\bMenimbang\b|\bMengingat\b|\bperihal\b|\bbahwa\b",
            head[:400],
            maxsplit=1,
            flags=re.IGNORECASE,
        )[0]
        refs = find_regulation_refs(own_head, include_aliases=False)
        if refs:
            result.ref = refs[0]

    main_body = re.split(r"\n\s*PENJELASAN\s*(?:\n|ATAS)", body_text, maxsplit=1)[0]
    flat = collapse_whitespace(main_body)

    enacted = _ENACTED.search(flat)
    if enacted:
        result.enactment_date = parse_date(enacted.group(1))
    promulgated = _PROMULGATED.search(flat)
    if promulgated:
        result.promulgation_date = parse_date(promulgated.group(1))

    after = _EFFECTIVE_AFTER.search(flat)
    effective = _EFFECTIVE.search(flat)
    if after:
        base = result.promulgation_date if after.group("base").lower() == "diundangkan" else result.enactment_date
        result.effective_rule = collapse_whitespace(after.group(0))
        if base:
            result.effective_date = add_period(base, int(after.group("n")), after.group("unit"))
    elif effective:
        what = effective.group("what").lower()
        result.effective_rule = collapse_whitespace(effective.group(0))
        if what == "diundangkan":
            result.effective_date = result.promulgation_date
        elif what == "ditetapkan":
            result.effective_date = result.enactment_date
        else:
            result.effective_date = parse_date(effective.group("what"))

    if result.subject:
        amendment = _AMENDMENT_SUBJECT.match(result.subject)
        if amendment:
            result.is_amendment = True
            own_key = result.ref.key if result.ref else None
            result.amends = [
                ref
                for ref in find_regulation_refs(amendment.group("target"), include_aliases=False)
                if ref.key != own_key
            ][:1]

    result.revokes = extract_revocations(flat, own=result.ref)
    return result


_ITEM_MARKER = re.compile(r"(?:^|[;:])\s*(?:dan\s+|atau\s+)?(?:[a-z]|\d{1,2})\.\s")
_PREDICATE = re.compile(r"\b(?:dinyatakan|berlaku|dicabut)\b", re.IGNORECASE)
_ARTICLE_SCOPE = re.compile(r"\b(?:Pasal|ayat|Bab|Lampiran)\b", re.IGNORECASE)


@dataclass(frozen=True)
class Revocation:
    ref: RegulationRef
    partial: bool
    scope: str | None = None


def extract_revocations(flat_text: str, *, own: RegulationRef | None) -> list[Revocation]:
    """Regulations revoked by this text ("... dicabut dan dinyatakan tidak berlaku").

    The predicate is scoped to its enumerated clause: in

        "a. ... dinyatakan tetap berlaku; b. POJK X ... dinyatakan tidak berlaku bagi
        Lembaga Penjamin; dan c. Pasal 71 ... POJK Y ..., dicabut dan dinyatakan tidak
        berlaku."

    only item *c* is a revocation, and because it names articles it is partial (POJK Y
    stays in force apart from those articles). Items without their own predicate
    ("a. PBI A; b. PBI B; dan c. PBI C, dicabut ...") share the final predicate.
    """
    results: dict[str, Revocation] = {}
    own_key = own.key if own else None
    for match in _REVOCATION.finditer(flat_text):
        window_start = max(0, match.start() - 4000)
        window = flat_text[window_start : match.start()]
        anchor = max(window.rfind("Pada saat"), window.rfind("pada saat"))
        if anchor >= 0:
            window = window[anchor:]
        boundaries = [m.start() for m in _ITEM_MARKER.finditer(window)]
        items: list[str] = []
        if boundaries:
            edges = [*boundaries, len(window)]
            items = [window[edges[i] : edges[i + 1]] for i in range(len(boundaries))]
        else:
            items = [window]
        selected = [items[-1]]
        for item in reversed(items[:-1]):
            if _PREDICATE.search(item):
                break
            selected.append(item)
        for item in selected:
            for ref in find_regulation_refs(item, include_aliases=False):
                if ref.key == own_key:
                    continue
                prefix = item[: max(0, ref.start)]
                partial = bool(_ARTICLE_SCOPE.search(prefix))
                scope = None
                if partial:
                    scope = collapse_whitespace(re.sub(r"^[;:\s]*(?:dan|atau)?\s*[a-z0-9]{1,2}\.\s*", "", prefix))[:200]
                existing = results.get(ref.key)
                if existing is None or (existing.partial and not partial):
                    results[ref.key] = Revocation(ref=ref, partial=partial, scope=scope)
    return list(results.values())


# ---------------------------------------------------------------------------------------
# Article references (for query understanding and answer verification)
# ---------------------------------------------------------------------------------------

_ARTICLE_REF = re.compile(
    r"\bPasal\s+(?P<article>\d+[A-Z]?(?:\.\d+)?|[IVXLC]+)\b"
    r"(?:\s+ayat\s*\((?P<paragraph>\d+[a-z]?)\))?"
    r"(?:\s+huruf\s+(?P<clause>[a-z]))?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ArticleRef:
    article: str
    paragraph: str | None = None
    clause: str | None = None

    @property
    def label(self) -> str:
        label = f"Pasal {self.article}"
        if self.paragraph:
            label += f" ayat ({self.paragraph})"
        if self.clause:
            label += f" huruf {self.clause}"
        return label


def find_article_refs(text: str) -> list[ArticleRef]:
    refs: list[ArticleRef] = []
    for match in _ARTICLE_REF.finditer(text):
        article = match.group("article")
        article = article.upper() if not article[0].isdigit() else article.upper()
        ref = ArticleRef(article, match.group("paragraph"), match.group("clause"))
        if ref not in refs:
            refs.append(ref)
    return refs
