"""Domain vocabulary for query understanding and keyword expansion.

Regulations use formal Indonesian legal terms; users ask with abbreviations, English
terms or colloquialisms ("pinjol", "governance", "paylater"). Deterministic expansion
bridges that gap for keyword search at zero cost, and makes intent/entity detection
predictable. Extend these tables to add vocabulary - no code changes needed elsewhere.
"""

import functools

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
    misal umpama umpamanya andaikan seandainya punya kira kira-kira kirakira sekitar sekian segini
    segitu tiba tiba-tiba tiba2 mendadak lipat dapet dpt gimana gmn gak nggak enggak tdk yg dgn utk
    aku gue gw dong sih aja kok nih tuh deh banget cuma cuman hanya sama ketika
    per sebesar sebanyak juta jt miliar milyar ribu rb triliun rp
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
    "perantara pedagang efek": (
        "stockbit", "ajaib", "bibit", "ipot", "indo premier", "mirae", "sekuritas", "broker",
        "aplikasi saham", "aplikasi investasi",
    ),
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

# Colloquial triggers that only mean a legal concept in one domain ("gaji", "PT",
# "pendapatan"); kept out of SYNONYMS so they do not add tax topics to finance queries.
# Canonical names are the phrases the regulations use (PP 58/2023 "penghasilan sehubungan
# dengan pekerjaan", UU PPh Pasal 17 "lapisan penghasilan kena pajak", UU PPN Pasal 9
# "Pajak Masukan ... dikreditkan", PP 41/1994 "transaksi penjualan saham di bursa efek").
# Avoid bare words that match unrelated text ("naik", "saham") and numeric variants
# ("0,1%" becomes the words "0" and "1").
DOMAIN_SYNONYMS: dict[str, dict[str, tuple[str, ...]]] = {
    "tax": {
        "penghasilan sehubungan dengan pekerjaan": (
            "gaji", "upah", "honorarium", "tunjangan", "salary", "wage", "take home pay",
            "tunjangan hari raya", "bonus", "penghasilan karyawan", "penghasilan pegawai",
        ),
        "pajak penghasilan pasal 21": ("gaji", "upah", "karyawan", "pegawai tetap", "pemotongan pph 21"),
        "tarif efektif": ("tarif efektif rata-rata", "tarif ter", "ter pph 21", "tarif efektif bulanan"),
        "penghasilan tidak kena pajak": (
            "ptkp", "tanggungan", "status kawin", "lajang", "belum menikah", "sudah menikah",
        ),
        "lapisan penghasilan kena pajak": (
            "tarif progresif", "tarif pasal 17", "tax bracket", "lapisan tarif", "tarif pph orang pribadi",
        ),
        "wajib pajak badan": (
            "pt", "perseroan terbatas", "perseroan", "perusahaan", "badan usaha", "pph badan", "pajak badan",
            "pajak perusahaan", "corporate tax", "corporate income tax",
        ),
        "peredaran bruto": (
            "omzet", "omset", "pendapatan", "pendapatan kotor", "revenue", "turnover", "penjualan bruto",
            "total penjualan",
        ),
        "wajib pajak yang memiliki peredaran bruto tertentu": (
            "umkm", "usaha mikro", "usaha kecil", "pajak umkm", "pph umkm", "pph final umkm",
        ),
        "pengurangan tarif": ("pasal 31e", "fasilitas tarif", "diskon tarif", "potongan tarif"),
        "penghasilan kena pajak": (
            "laba", "laba bersih", "laba fiskal", "keuntungan usaha", "taxable income", "profit",
        ),
        "pengkreditan pajak masukan": (
            "pajak masukan", "pajak keluaran", "ppn masukan", "ppn keluaran", "input tax", "output tax",
            "kredit pajak masukan", "dikreditkan", "mengkreditkan", "selisih ppn", "selisihnya",
            "ppn yang sama", "ppn kurang bayar", "ppn lebih bayar",
        ),
        "transaksi penjualan saham di bursa efek": (
            "jual saham", "menjual saham", "penjualan saham", "saham dijual", "capital gain",
            "keuntungan penjualan saham", "untung saham", "saham naik", "sahamnya naik", "harga saham naik",
            "kenaikan harga saham", "pph final saham", "trading saham", "kali lipat", "lipat",
        ),
        "tambahan kemampuan ekonomis": (
            "kenaikan nilai", "kenaikan harga", "belum dijual", "belum direalisasi", "unrealized",
            "floating profit", "keuntungan modal", "capital gain", "kali lipat", "lipat",
        ),
        "dividen": ("deviden", "dividend", "pembagian laba"),
    },
}


# Concepts a calculation needs although the question does not name them, added only when
# the user asks for an amount: PPh 21 on a salary is computed on the annual income with
# the Pasal 17 ayat (1) huruf a layers of UU PPh ("lapisan penghasilan kena pajak"), which
# the monthly-withholding rules (PP 58/2023, PMK 168/2023) cite rather than restate.
CALCULATION_TOPICS: dict[str, dict[str, tuple[str, ...]]] = {
    "tax": {
        "pajak penghasilan pasal 21": ("lapisan penghasilan kena pajak",),
    },
}


@functools.lru_cache
def synonyms_for(domain: str) -> dict[str, tuple[str, ...]]:
    """SYNONYMS plus the domain's own vocabulary (variants of a shared canonical are merged)."""
    merged = dict(SYNONYMS)
    for canonical, variants in DOMAIN_SYNONYMS.get(domain, {}).items():
        merged[canonical] = tuple(dict.fromkeys((*merged.get(canonical, ()), *variants)))
    return merged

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
    "PPN": (
        "ppn", "pajak pertambahan nilai", "vat", "pajak masukan", "pajak keluaran", "faktur pajak",
        "pengusaha kena pajak", "pkp",
    ),
    "PPnBM": ("ppnbm", "barang mewah"),
    "PPh": (
        "pph", "pajak penghasilan", "income tax", "penghasilan", "gaji", "upah", "pph 21", "pph badan", "ptkp",
        "dividen", "capital gain", "penjualan saham", "umkm",
    ),
    "PBB": ("pbb", "pajak bumi dan bangunan"),
    "BPHTB": ("bphtb",),
    "BM": ("bea meterai", "meterai", "materai"),
    "KUP": ("kup", "tata cara perpajakan", "sanksi pajak", "keberatan", "banding", "npwp", "spt"),
}

# Terms that strongly suggest the other domain (used to hint a domain switch).
DOMAIN_HINTS: dict[str, tuple[str, ...]] = {
    "tax": (
        "pajak", "ppn", "pph", "ppnbm", "pbb", "bphtb", "meterai", "materai", "npwp", "spt",
        "faktur", "djp", "wajib pajak", "tax", "kup", "restitusi", "coretax", "gaji", "ptkp", "pph 21",
        "pph badan", "pajak masukan", "pajak keluaran", "kena pajak", "tarif pajak",
    ),
    "finance": (
        "ojk", "bank indonesia", "pojk", "pbi", "padg", "seojk", "perbankan", "kredit",
        "asuransi", "pasar modal", "sistem pembayaran", "fintech", "pinjol", "bpr", "lpbbti",
    ),
}

# Words found in nearly every text of a domain (or only amount units there): kept inside
# topic phrases, never used as single-word concepts, which would make any chunk "relevant".
DOMAIN_GENERIC_WORDS: dict[str, frozenset[str]] = {
    "tax": frozenset({"pajak", "perpajakan", "kena", "dikenakan", "dikenai", "rupiah"}),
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
