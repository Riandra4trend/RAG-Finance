"""Domain vocabulary for query understanding and keyword expansion.

Regulations use formal Indonesian legal terms; users ask with abbreviations, English
terms or colloquialisms ("pinjol", "governance", "paylater"). Deterministic expansion
bridges that gap for keyword search at zero cost, and makes intent/entity detection
predictable. Extend these tables to add vocabulary - no code changes needed elsewhere.
"""

STOPWORDS = frozenset(
    """
    apa apakah bagaimana berapa kapan dimana mengapa kenapa siapa mana yang dan atau di ke dari
    untuk dengan pada dalam oleh sebagai akan juga tidak bukan adalah ialah yaitu yakni ini itu
    tersebut saja bisa dapat ada harus perlu mohon tolong jelaskan sebutkan berikan tentang
    mengenai terkait perihal atas bagi kepada terhadap serta agar supaya jika bila kalau maka
    sudah telah masih sedang saat sekarang kini saya kami kita anda mereka nya pun lah kah
    secara seperti sehingga karena bahwa hal hal-hal para suatu sebuah seluruh semua setiap
    lebih kurang sangat paling cara aturan ketentuan regulasi peraturan apa-apa diatur mengatur
    menurut sesuai berdasarkan isi bunyi isinya maksud dimaksud contoh misalnya terhadapnya
    the of and or in on for to what how is are which about a an with by regarding
    """.split()
)

# Canonical phrase -> expansions (all lowercase). Used symmetrically for expansion.
SYNONYMS: dict[str, tuple[str, ...]] = {
    "tata kelola": ("governance", "good corporate governance", "gcg"),
    "manajemen risiko": ("risk management", "pengelolaan risiko"),
    "teknologi informasi": ("ti", "it", "information technology", "sistem informasi"),
    "pelindungan konsumen": ("perlindungan konsumen", "consumer protection", "pengaduan konsumen"),
    "anti pencucian uang": ("apu", "aml", "anti money laundering", "pencucian uang", "apu ppt"),
    "pencegahan pendanaan terorisme": ("ppt", "cft", "pendanaan terorisme"),
    "prinsip mengenal nasabah": ("kyc", "know your customer", "customer due diligence", "cdd"),
    "layanan pendanaan bersama berbasis teknologi informasi": (
        "lpbbti", "pinjol", "pinjaman online", "p2p lending", "fintech lending", "peer to peer lending",
    ),
    "buy now pay later": ("bnpl", "paylater", "pay later", "paylater"),
    "aset kripto": ("kripto", "crypto", "cryptocurrency", "aset keuangan digital", "bitcoin"),
    "uang elektronik": ("e-money", "emoney", "dompet digital", "e-wallet", "ewallet"),
    "sistem pembayaran": ("payment system", "pembayaran", "payment"),
    "quick response code indonesian standard": ("qris", "qr code"),
    "kewajiban penyediaan modal minimum": ("kpmm", "car", "capital adequacy ratio", "rasio kecukupan modal"),
    "batas maksimum pemberian kredit": ("bmpk", "legal lending limit"),
    "kredit bermasalah": ("npl", "non performing loan", "kualitas aset", "npf"),
    "cadangan kerugian penurunan nilai": ("ckpn", "impairment", "pencadangan"),
    "rasio kecukupan likuiditas": ("lcr", "liquidity coverage ratio", "likuiditas"),
    "rasio pendanaan stabil bersih": ("nsfr", "net stable funding ratio"),
    "bank perekonomian rakyat": ("bpr", "bank perkreditan rakyat"),
    "bank perekonomian rakyat syariah": ("bprs", "bank pembiayaan rakyat syariah"),
    "bank umum syariah": ("bus", "perbankan syariah", "bank syariah"),
    "unit usaha syariah": ("uus",),
    "bank umum konvensional": ("buk",),
    "bank umum": ("commercial bank", "commercial banks"),
    "persyaratan": ("requirement", "requirements"),
    "lembaga jasa keuangan": ("ljk", "financial institution", "industri jasa keuangan"),
    "industri keuangan non bank": ("iknb", "non bank"),
    "perusahaan pembiayaan": ("multifinance", "leasing", "pembiayaan"),
    "perusahaan asuransi": ("asuransi", "insurance", "perasuransian"),
    "dana pensiun": ("pension fund", "dapen"),
    "pasar modal": ("capital market", "bursa efek", "saham", "efek"),
    "keuangan berkelanjutan": ("esg", "sustainable finance", "green finance", "taksonomi hijau"),
    "direksi": ("board of directors", "bod"),
    "dewan komisaris": ("board of commissioners", "boc", "komisaris"),
    "sanksi administratif": ("sanksi", "penalty", "denda", "hukuman", "konsekuensi"),
    "laporan berkala": ("pelaporan", "reporting", "laporan bulanan", "laporan tahunan"),
    "suku bunga": ("interest rate", "bunga"),
    "valuta asing": ("valas", "foreign exchange", "forex", "fx"),
    "lindung nilai": ("hedging", "hedge"),
    "operasi moneter": ("monetary operation", "moneter"),
    # Tax
    "pajak pertambahan nilai": ("ppn", "vat", "value added tax"),
    "pajak penjualan atas barang mewah": ("ppnbm", "luxury tax"),
    "pajak penghasilan": ("pph", "income tax"),
    "pajak penghasilan pasal 21": ("pph 21", "pph pasal 21", "pajak karyawan", "pajak gaji"),
    "pajak penghasilan pasal 23": ("pph 23", "pph pasal 23"),
    "pajak penghasilan pasal 26": ("pph 26", "pph pasal 26", "wajib pajak luar negeri"),
    "pajak penghasilan final": ("pph final", "pph pasal 4 ayat 2", "pph 4 ayat 2"),
    "pajak bumi dan bangunan": ("pbb", "property tax"),
    "bea perolehan hak atas tanah dan bangunan": ("bphtb",),
    "bea meterai": ("materai", "meterai", "stamp duty"),
    "ketentuan umum dan tata cara perpajakan": ("kup", "tata cara perpajakan"),
    "nomor pokok wajib pajak": ("npwp", "tax id"),
    "surat pemberitahuan": ("spt", "tax return", "pelaporan pajak"),
    "faktur pajak": ("e-faktur", "efaktur", "invoice"),
    "pengusaha kena pajak": ("pkp",),
    "wajib pajak": ("taxpayer", "wp"),
    "penghindaran pajak berganda": ("p3b", "tax treaty", "perjanjian penghindaran pajak berganda"),
    "pajak minimum global": ("global minimum tax", "pillar two", "pilar dua", "globe"),
    "perdagangan melalui sistem elektronik": ("pmse", "e-commerce", "ecommerce", "digital", "jasa digital"),
    "keberatan": ("tax objection", "sengketa pajak"),
    "banding": ("tax appeal", "pengadilan pajak"),
    "restitusi": ("refund", "pengembalian kelebihan pembayaran pajak"),
    "coretax": ("sistem inti administrasi perpajakan", "psiap"),
}

INSTITUTIONS: dict[str, tuple[str, ...]] = {
    "OJK": ("ojk", "otoritas jasa keuangan"),
    "BI": ("bank indonesia", " bi ", "bi,", "bi.", "bi?"),
    "DJP": ("djp", "direktorat jenderal pajak", "ditjen pajak", "dirjen pajak"),
    "Kemenkeu": ("kemenkeu", "kementerian keuangan", "menteri keuangan"),
}

INSTITUTION_ISSUERS = {
    "OJK": "Otoritas Jasa Keuangan",
    "BI": "Bank Indonesia",
    "DJP": "Direktorat Jenderal Pajak",
    "Kemenkeu": "Kementerian Keuangan",
}

TAX_TYPES: dict[str, tuple[str, ...]] = {
    "PPN": ("ppn", "pajak pertambahan nilai", "vat"),
    "PPnBM": ("ppnbm", "barang mewah"),
    "PPh": ("pph", "pajak penghasilan", "income tax"),
    "PBB": ("pbb", "pajak bumi dan bangunan"),
    "BPHTB": ("bphtb",),
    "BM": ("bea meterai", "meterai", "materai"),
    "KUP": ("kup", "tata cara perpajakan", "sanksi pajak", "keberatan", "banding", "npwp", "spt"),
}

# Terms that strongly suggest the other domain (used to hint a domain switch).
DOMAIN_HINTS: dict[str, tuple[str, ...]] = {
    "tax": (
        "pajak", "ppn", "pph", "ppnbm", "pbb", "bphtb", "meterai", "materai", "npwp", "spt",
        "faktur", "djp", "wajib pajak", "tax", "kup", "restitusi", "coretax",
    ),
    "finance": (
        "ojk", "bank indonesia", "pojk", "pbi", "padg", "seojk", "perbankan", "kredit",
        "asuransi", "pasar modal", "sistem pembayaran", "fintech", "pinjol", "bpr", "lpbbti",
    ),
}

DOCUMENT_TYPE_WORDS: dict[str, tuple[str, ...]] = {
    "POJK": ("pojk", "peraturan ojk", "peraturan otoritas jasa keuangan"),
    "SEOJK": ("seojk", "se ojk", "surat edaran ojk", "surat edaran otoritas jasa keuangan"),
    "PADK": ("padk", "peraturan adk"),
    "PBI": ("pbi", "peraturan bank indonesia"),
    "PADG": ("padg", "peraturan anggota dewan gubernur"),
    "SEBI": ("sebi", "se bi", "surat edaran bank indonesia"),
    "UU": ("undang-undang", "undang undang", " uu "),
    "PP": ("peraturan pemerintah",),
    "PMK": ("pmk", "peraturan menteri keuangan"),
    "PER-DJP": ("per dirjen", "peraturan dirjen pajak", "peraturan direktur jenderal pajak", "per-"),
    "SE-DJP": ("se dirjen", "surat edaran dirjen pajak"),
}
