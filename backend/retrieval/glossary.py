"""Domain vocabulary for query understanding and keyword expansion.

Regulations use formal Indonesian legal terms; users ask with abbreviations, English
terms or colloquialisms ("pinjol", "governance", "paylater", "bayar jasa ke vendor").
Deterministic expansion bridges that gap for keyword search at zero cost, and makes
intent/entity detection predictable. Extend these tables to add vocabulary - no code
changes needed elsewhere.

Matching (``lexicon.compile_term``) is stem aware: a base word also matches its derived
forms ("sewa": "disewa", "persewaan"; "pajak": "perpajakan"), a derived word only itself
("pendapatan" is not "dapat"), clitics never count ("pajaknya" is "pajak"), and
"a + b" matches when both parts occur in one clause of the question ("sewa + ruko":
"Ruko saya disewa sebuah PT").
"""

import functools

# Never searched or required. "konteks" marks the earlier question in a follow-up's deterministic
# rewrite ("q (konteks: ...)", memory.fallback_rewrite).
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
    beda berbeda bedanya lain lainnya ga ngga sebulan setahun perbulan pertahun
    ya emang memang katanya kata bilang tau tahu udah belum mau ingin buat pakai pake tiap gede lumayan
    konteks
    """.split()
)

# Canonical phrase -> expansions (all lowercase), shared by every domain. Variants that never
# occur in regulations (brand names, slang) are listed in TRIGGER_ONLY.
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
# "pendapatan", "vendor"); kept out of SYNONYMS so they do not add tax topics to finance
# queries. Canonical names are the phrases the regulations use (PP 58/2023 "penghasilan
# sehubungan dengan pekerjaan", UU PPh Pasal 17 "lapisan penghasilan kena pajak", UU PPN
# Pasal 9 "Pajak Masukan ... dikreditkan", PMK 64/2022 "Barang Hasil Pertanian Tertentu").
# Avoid bare words that match unrelated text ("naik", "saham", "jual") and numeric variants
# ("0,1%" becomes the words "0" and "1"); pair such words instead ("jual + barang").
# Canonicals with "dan/atau" are cut before it: Postgres does not read "dan/atau" as two words.
DOMAIN_SYNONYMS: dict[str, dict[str, tuple[str, ...]]] = {
    "tax": {
        # -- PPh 21: employees and other individuals ----------------------------------------
        "penghasilan sehubungan dengan pekerjaan": (
            "gaji", "upah", "honorarium", "tunjangan", "salary", "wage", "take home pay",
            "tunjangan hari raya", "bonus", "penghasilan karyawan", "penghasilan pegawai",
            "thr", "gaji ke-13", "uang lembur", "lembur",
        ),
        "pajak penghasilan pasal 21": ("gaji", "upah", "karyawan", "pegawai tetap", "pemotongan pph 21"),
        "tarif efektif": (
            "tarif efektif rata-rata", "tarif ter", "ter pph 21", "tarif efektif bulanan", "tarif efektif harian",
            "ter", "slip gaji", "potongan + gaji",
        ),
        "penghasilan tidak kena pajak": (
            "ptkp", "tanggungan", "status kawin", "lajang", "belum menikah", "sudah menikah",
            "nikah", "sudah kawin",
        ),
        "lapisan penghasilan kena pajak": (
            "tarif progresif", "tarif pasal 17", "tax bracket", "lapisan tarif", "tarif pph orang pribadi",
        ),
        "bukan pegawai": (
            "tenaga ahli", "pekerja lepas", "pekerjaan bebas", "freelancer", "freelance", "konsultan perorangan",
            "konsultan + perorangan", "konsultan + orang pribadi", "narasumber", "pembicara", "influencer",
            "content creator", "youtuber", "selebgram", "desainer lepas",
        ),
        "pegawai tidak tetap": (
            "tenaga kerja lepas", "upah harian", "pekerja harian", "karyawan harian", "buruh harian",
            "harian lepas", "gaji harian", "dibayar + per hari", "upah + per hari", "gaji + per hari",
        ),
        "uang pesangon": (
            "pesangon", "uang manfaat pensiun", "tunjangan hari tua", "jaminan hari tua", "phk", "jht",
        ),
        "natura": (
            "kenikmatan", "imbalan dalam bentuk natura", "fasilitas kantor", "mobil dinas", "rumah dinas",
            "fasilitas karyawan", "benefit karyawan", "tunjangan natura", "makan siang gratis",
        ),
        # -- PPh 23 / 26: paying another business, or abroad ---------------------------------
        "pajak penghasilan pasal 23": (
            "imbalan jasa lain", "jasa lain", "vendor", "rekanan", "penyedia jasa", "subkon",
            "subkontraktor", "outsourcing", "alih daya", "jasa konsultan", "jasa manajemen", "jasa teknik",
            "management fee", "fee jasa", "fee konsultan", "sewa + alat", "sewa + excavator", "sewa + ekskavator",
            "sewa + kendaraan", "sewa + mobil", "sewa + mesin", "sewa + genset", "rental + alat", "rental + mobil",
            "rental + kendaraan",
        ),
        "royalti": ("royalty", "bayar + lisensi"),
        "pajak penghasilan pasal 26": (
            "subjek pajak luar negeri", "vendor luar negeri", "konsultan luar negeri", "perusahaan luar negeri",
        ),
        "penghindaran pajak berganda": ("surat keterangan domisili", "skd", "dgt form", "form dgt"),
        # -- PPh final (Pasal 4 ayat 2) -----------------------------------------------------------
        "pajak penghasilan final": ("pph 4 2", "pph pasal 4 2"),
        "persewaan tanah": (
            "sewa tanah", "persewaan bangunan", "sewa bangunan", "sewa + ruko", "sewa + rumah", "sewa + gedung",
            "sewa + kantor", "sewa + gudang", "sewa + toko", "sewa + kios", "sewa + apartemen", "sewa + tanah",
            "sewa + bangunan", "sewa + properti", "kontrakan", "ngontrak",
        ),
        "pengalihan hak atas tanah": (
            "pengalihan hak atas bangunan", "penjualan tanah", "penjualan rumah", "jual rumah", "jual tanah",
            "jual properti", "jual apartemen", "jual ruko", "jual bangunan", "tanah + dijual", "rumah + dijual",
        ),
        "jasa konstruksi": (
            "pekerjaan konstruksi", "pelaksanaan konstruksi", "konsultansi konstruksi", "kontraktor", "renovasi",
            "borongan", "proyek konstruksi",
        ),
        "bunga deposito dan tabungan": (
            "bunga deposito", "bunga tabungan", "diskonto sertifikat bank indonesia", "deposito",
            "tabungan + bunga", "bunga bank",
        ),
        "hadiah undian": ("undian", "doorprize", "giveaway", "menang + hadiah"),
        # -- PPh badan, UMKM ----------------------------------------------------------------------
        "wajib pajak badan": (
            "pph badan", "pajak badan", "pajak perusahaan", "corporate tax", "corporate income tax",
            "penghasilan badan", "wp badan",
        ),
        "peredaran bruto": (
            "omzet", "omset", "pendapatan", "pendapatan kotor", "revenue", "turnover", "penjualan bruto",
            "total penjualan",
        ),
        "wajib pajak yang memiliki peredaran bruto tertentu": (
            "umkm", "usaha mikro", "usaha kecil", "pajak umkm", "pph umkm", "pph final umkm", "jualan online",
            "toko online", "olshop", "setengah persen",
        ),
        "pengurangan tarif": (
            "pasal 31e", "fasilitas tarif", "diskon tarif", "potongan tarif", "fasilitas pengurangan tarif",
            "keringanan tarif", "keringanan pajak",
        ),
        "penghasilan kena pajak": (
            "laba", "laba bersih", "laba fiskal", "keuntungan usaha", "taxable income", "profit",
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
        "warisan": ("harta warisan", "hibah", "harta hibahan", "ahli waris", "diwariskan", "dihibahkan"),
        # -- PPh 22, imports, marketplaces ------------------------------------------------------
        "pajak penghasilan pasal 22": ("pph 22", "pph pasal 22"),
        "impor": ("importir", "pengimpor", "impor barang", "barang dari luar negeri", "beli + dari luar negeri"),
        "bea masuk": ("kepabeanan", "pabean", "bea cukai"),
        "pajak dalam rangka impor": ("pdri",),
        "penyelenggara perdagangan melalui sistem elektronik": (
            "ppmse", "penyelenggara pmse", "marketplace", "lokapasar", "shopee", "tokopedia", "lazada",
            "bukalapak", "tiktok shop", "blibli",
        ),
        "perdagangan melalui sistem elektronik": (
            "netflix", "spotify", "youtube premium", "disney", "langganan + luar negeri",
            "layanan + luar negeri", "aplikasi luar negeri", "streaming",
        ),
        # -- PPN ----------------------------------------------------------------------------------
        "penyerahan barang kena pajak": (
            "barang kena pajak", "bkp", "penyerahan bkp", "jual + barang", "penjualan barang", "jual + produk",
        ),
        "penyerahan jasa kena pajak": ("jasa kena pajak", "jkp", "penyerahan jkp"),
        "tarif pajak pertambahan nilai": (
            "tarif ppn", "ppn 12", "ppn 11", "ppn + naik", "kenaikan + ppn", "ppn + persen", "struk belanja",
        ),
        "nilai lain": ("dasar pengenaan pajak berupa nilai lain", "dpp nilai lain"),
        "kawasan berikat": (
            "tempat penimbunan berikat", "gudang berikat", "pengusaha kawasan berikat", "bonded zone", "bonded",
        ),
        "tidak dipungut": ("ppn tidak dipungut", "fasilitas tidak dipungut"),
        "dibebaskan dari pengenaan pajak pertambahan nilai": (
            "pembebasan ppn", "ppn dibebaskan", "fasilitas pembebasan", "barang kebutuhan pokok", "bebas ppn",
            "tidak kena ppn", "sembako",
        ),
        "barang hasil pertanian tertentu": (
            "hasil pertanian", "hasil perkebunan", "cangkang", "sawit", "kelapa sawit", "tandan buah segar",
            "karet", "kakao", "kopi", "cengkeh", "kopra", "tbs", "komoditas pertanian", "komoditas perkebunan",
            "petani", "hasil kebun", "hasil tani",
        ),
        "pengkreditan pajak masukan": (
            "pajak masukan", "pajak keluaran", "ppn masukan", "ppn keluaran", "input tax", "output tax",
            "kredit pajak masukan", "dikreditkan", "mengkreditkan", "selisih ppn", "selisihnya",
            "ppn yang sama", "ppn kurang bayar", "ppn lebih bayar",
        ),
        "pengusaha kecil": (
            "batasan pengusaha kecil", "jadi pkp", "wajib pkp", "wajib + pkp", "daftar pkp", "pengukuhan pkp",
            "4,8 miliar",
        ),
        "ekspor barang kena pajak": (
            "ekspor bkp", "ekspor barang", "ekspor", "eksportir", "jual + ke luar negeri", "kirim + ke luar negeri",
            "pembeli luar negeri",
        ),
        "ekspor jasa kena pajak": ("ekspor jasa", "ekspor jkp", "klien luar negeri", "jasa + ke luar negeri"),
        "pajak penjualan atas barang mewah": ("barang mewah", "mobil mewah"),
        "bea meterai": ("meterai elektronik", "e-meterai", "emeterai"),
        "cukai": (
            "barang kena cukai", "pita cukai", "rokok", "vape", "rokok elektrik", "minuman beralkohol", "mmea",
            "hasil tembakau",
        ),
        # -- KUP: filing, payment, identity -------------------------------------------------------
        "surat pemberitahuan tidak disampaikan": (
            "tidak menyampaikan surat pemberitahuan", "terlambat menyampaikan surat pemberitahuan",
            "keterlambatan penyampaian surat pemberitahuan", "telat lapor", "terlambat lapor", "lupa lapor",
            "belum lapor", "tidak lapor", "telat + spt", "lupa + spt", "terlambat + spt", "lewat + spt",
        ),
        "sanksi administrasi berupa bunga": (
            "bunga keterlambatan", "sanksi bunga", "telat bayar", "terlambat bayar", "telat setor",
            "terlambat setor", "telat + bayar pajak", "telat + setor pajak",
        ),
        "nomor induk kependudukan": ("nik", "ktp", "e-ktp"),
        "bukti pemotongan": ("bukti potong", "bupot", "e-bupot"),
        "pajak penghasilan pasal 25": ("pph 25", "pph pasal 25", "angsuran pajak", "angsuran pph", "cicilan pajak"),
        "aset kripto": ("trading kripto", "exchange kripto", "indodax", "tokocrypto"),
    },
}

# Variants that find a topic in a question but never occur in regulations (brand names,
# slang, the user's side of a transaction): they are not searched for.
TRIGGER_ONLY = frozenset(
    """
    stockbit ajaib bibit ipot mirae broker vendor rekanan subkon freelancer freelance influencer youtuber
    selebgram thr ter kontrakan ngontrak olshop doorprize giveaway phk jht shopee tokopedia lazada bukalapak
    blibli netflix spotify disney streaming bonded tbs petani sembako indodax tokocrypto ktp bupot ruko
    excavator ekskavator rental
    """.split()
) | frozenset(
    {
        "aplikasi saham", "aplikasi investasi", "indo premier", "take home pay", "gaji ke-13", "slip gaji",
        "sudah kawin", "konsultan perorangan", "content creator", "desainer lepas", "karyawan harian",
        "buruh harian", "gaji harian", "benefit karyawan", "fasilitas karyawan", "fasilitas kantor",
        "makan siang gratis", "tunjangan natura", "management fee", "fee jasa", "fee konsultan",
        "vendor luar negeri", "konsultan luar negeri", "perusahaan luar negeri", "form dgt", "dgt form",
        "penjualan rumah", "proyek konstruksi", "bunga bank", "pajak perusahaan", "wp badan", "jualan online",
        "toko online", "setengah persen", "keringanan tarif", "keringanan pajak", "diskon tarif",
        "untung saham", "saham naik", "sahamnya naik", "harga saham naik", "trading saham", "kali lipat",
        "barang dari luar negeri", "tiktok shop", "youtube premium", "aplikasi luar negeri", "ppn 12", "ppn 11",
        "struk belanja", "bebas ppn", "tidak kena ppn", "hasil kebun", "hasil tani", "selisih ppn", "ppn yang sama",
        "jadi pkp", "wajib pkp", "daftar pkp", "pengukuhan pkp", "4,8 miliar", "pembeli luar negeri",
        "klien luar negeri", "mobil mewah", "rokok elektrik", "telat lapor", "terlambat lapor", "lupa lapor",
        "belum lapor", "tidak lapor", "telat bayar", "terlambat bayar", "telat setor", "terlambat setor",
        "e-ktp", "trading kripto", "exchange kripto", "cicilan pajak", "harian lepas", "rumah dinas", "mobil dinas",
        "penyedia jasa", "subkontraktor", "outsourcing", "alih daya", "jual rumah", "jual tanah", "jual properti",
        "jual apartemen", "jual ruko", "jual bangunan",
    }
)

# Weak triggers: they suggest a topic only when no more specific topic of the question explains
# them (WEAK_TRIGGER_BLOCKERS). "Perusahaan saya bayar jasa ke vendor" is about withholding PPh 23,
# not the company's own income tax; paying for a service is PPh 23 unless it is a foreign digital
# service (PMSE), an individual's work (PPh 21), a rent of buildings or construction (PPh final).
WEAK_TRIGGERS: dict[str, dict[str, tuple[str, ...]]] = {
    "tax": {
        "wajib pajak badan": ("pt", "perseroan terbatas", "perseroan", "perusahaan", "badan usaha", "cv"),
        "pajak penghasilan pasal 23": ("bayar + jasa",),
    },
}
WITHHOLDING_TOPICS = frozenset(
    {
        "pajak penghasilan pasal 21", "pajak penghasilan pasal 23", "pajak penghasilan pasal 26", "bukan pegawai",
        "pegawai tidak tetap", "penghasilan sehubungan dengan pekerjaan", "tarif efektif", "uang pesangon",
        "natura", "royalti", "persewaan tanah", "jasa konstruksi", "bukti pemotongan", "dividen", "hadiah undian",
        "bunga deposito dan tabungan", "pajak penghasilan pasal 22", "penyelenggara perdagangan melalui sistem elektronik",
    }
)
WEAK_TRIGGER_BLOCKERS: dict[str, frozenset[str]] = {
    "wajib pajak badan": WITHHOLDING_TOPICS,
    "pajak penghasilan pasal 23": frozenset(
        {
            "perdagangan melalui sistem elektronik", "pajak penghasilan pasal 26", "bukan pegawai",
            "pegawai tidak tetap", "persewaan tanah", "jasa konstruksi", "ekspor jasa kena pajak",
            "penghasilan sehubungan dengan pekerjaan", "pajak penghasilan pasal 21",
        }
    ),
}

# Base words whose derived forms mean something else: matched as written (with clitics) only.
# "dikreditkan" is input tax crediting (tax), not a loan (finance).
EXACT_WORDS = frozenset({"kredit", "bunga", "ter", "wajib", "hasil", "bibit", "ajaib"})

# Concepts a calculation needs although the question does not name them, added only when
# the user asks for an amount: PPh 21 on a salary is computed on the annual income with
# the Pasal 17 ayat (1) huruf a layers of UU PPh ("lapisan penghasilan kena pajak"), which
# the monthly-withholding rules (PP 58/2023, PMK 168/2023) cite rather than restate.
CALCULATION_TOPICS: dict[str, dict[str, tuple[str, ...]]] = {
    "tax": {
        "pajak penghasilan pasal 21": ("lapisan penghasilan kena pajak",),
    },
}

# Concepts that come with a topic in the regulations although users do not name them: searched
# for (like CALCULATION_TOPICS), never required by the sufficiency gate. A sale into a Kawasan
# Berikat is "PPN tidak dipungut"; a rent of land or buildings is "PPh final".
RELATED_TOPICS: dict[str, dict[str, tuple[str, ...]]] = {
    "tax": {
        "kawasan berikat": ("tidak dipungut",),
        "barang hasil pertanian tertentu": ("pajak pertambahan nilai",),
        "penyerahan barang kena pajak": ("pajak pertambahan nilai",),
        "penyerahan jasa kena pajak": ("pajak pertambahan nilai",),
        "persewaan tanah": ("pajak penghasilan final",),
        "pengalihan hak atas tanah": ("pajak penghasilan final",),
        "jasa konstruksi": ("pajak penghasilan final",),
        "bunga deposito dan tabungan": ("pajak penghasilan final",),
        "hadiah undian": ("pajak penghasilan final",),
        "bukan pegawai": ("pajak penghasilan pasal 21",),
        "pegawai tidak tetap": ("pajak penghasilan pasal 21",),
        "uang pesangon": ("pajak penghasilan pasal 21",),
        "royalti": ("pajak penghasilan pasal 23",),
        "impor": ("pajak penghasilan pasal 22", "pajak pertambahan nilai"),
        "penyelenggara perdagangan melalui sistem elektronik": ("pajak penghasilan pasal 22",),
        "perdagangan melalui sistem elektronik": ("pajak pertambahan nilai",),
        "pengusaha kecil": ("pengusaha kena pajak",),
        "ekspor barang kena pajak": ("pajak pertambahan nilai",),
        "ekspor jasa kena pajak": ("pajak pertambahan nilai",),
        "surat pemberitahuan tidak disampaikan": ("sanksi administratif",),
    },
}

# Broad topics: they do not make a part of a question on their own (planner) and are not the
# anchor of its search.
GENERIC_TOPICS = frozenset(
    {
        "pajak penghasilan", "pajak pertambahan nilai", "wajib pajak", "wajib pajak badan", "peredaran bruto",
        "penghasilan kena pajak", "surat pemberitahuan", "pengusaha kena pajak", "nomor pokok wajib pajak",
        "sanksi administratif", "laporan berkala", "persyaratan", "penyerahan barang kena pajak",
        "penyerahan jasa kena pajak", "pajak penghasilan final", "ketentuan umum dan tata cara perpajakan",
    }
)

# Tax types a topic concerns (the DJP catalogue's jenis_pajak tags; TAX_TYPES keys).
TOPIC_TAX_TYPES: dict[str, tuple[str, ...]] = {
    **dict.fromkeys(
        (
            "pajak penghasilan pasal 23", "bukan pegawai", "pegawai tidak tetap", "uang pesangon", "natura",
            "royalti", "pajak penghasilan pasal 26", "penghindaran pajak berganda", "pajak penghasilan final",
            "persewaan tanah", "pengalihan hak atas tanah", "jasa konstruksi", "bunga deposito dan tabungan",
            "hadiah undian", "wajib pajak badan", "wajib pajak yang memiliki peredaran bruto tertentu",
            "pengurangan tarif", "transaksi penjualan saham di bursa efek", "dividen", "warisan",
            "pajak penghasilan pasal 22", "penyelenggara perdagangan melalui sistem elektronik", "tarif efektif",
            "pajak penghasilan pasal 25", "bukti pemotongan", "penghasilan tidak kena pajak",
            "pajak penghasilan pasal 21", "penghasilan sehubungan dengan pekerjaan", "lapisan penghasilan kena pajak",
            "penghasilan kena pajak",
        ),
        ("PPh",),
    ),
    **dict.fromkeys(
        (
            "penyerahan barang kena pajak", "penyerahan jasa kena pajak", "tarif pajak pertambahan nilai",
            "nilai lain", "kawasan berikat", "tidak dipungut", "dibebaskan dari pengenaan pajak pertambahan nilai",
            "barang hasil pertanian tertentu", "pengkreditan pajak masukan", "pengusaha kecil",
            "ekspor barang kena pajak", "ekspor jasa kena pajak", "perdagangan melalui sistem elektronik",
        ),
        ("PPN",),
    ),
    "impor": ("PPh", "PPN"),
    "aset kripto": ("PPh", "PPN"),
    "pajak dalam rangka impor": ("PPh", "PPN"),
    "pajak penjualan atas barang mewah": ("PPnBM",),
    "surat pemberitahuan tidak disampaikan": ("KUP",),
    "sanksi administrasi berupa bunga": ("KUP",),
    "nomor induk kependudukan": ("KUP",),
}

# For an "is this taxed?" question, the other taxes the transaction may carry: each becomes a
# part of the query plan with its own search and evidence (paying a vendor: PPh 23 if the
# vendor is a company, PPh 21 if an individual, PPN if the vendor is a PKP).
APPLICABLE_TAXES: dict[str, dict[str, tuple[str, ...]]] = {
    "tax": {
        "pajak penghasilan pasal 23": ("bukan pegawai", "penyerahan jasa kena pajak"),
        "penyerahan barang kena pajak": ("tarif pajak pertambahan nilai",),
        "barang hasil pertanian tertentu": ("tarif pajak pertambahan nilai",),
        "persewaan tanah": ("penyerahan jasa kena pajak",),
        "jasa konstruksi": ("penyerahan jasa kena pajak",),
    },
}

# How a part added for an applicable tax reads (the plan part's question, and the gap
# named in an answer when nothing supports it).
TOPIC_QUESTIONS: dict[str, str] = {
    "bukan pegawai": "PPh Pasal 21 bila penerima penghasilannya orang pribadi (bukan pegawai)",
    "penyerahan jasa kena pajak": "PPN atas penyerahan jasa kena pajak bila penyedianya Pengusaha Kena Pajak",
    "tarif pajak pertambahan nilai": "Tarif dan dasar pengenaan PPN atas penyerahan barang pada umumnya",
}

# The regulations' own wording for a topic: embedded for vector search, which finds
# statutory text far better from statutory phrasing than from the user's words.
TOPIC_SEARCH: dict[str, str] = {
    "pajak penghasilan pasal 23": (
        "pemotongan Pajak Penghasilan Pasal 23 atas imbalan jasa teknik, jasa manajemen, jasa konsultan dan jasa lain"
    ),
    "bukan pegawai": "Pajak Penghasilan Pasal 21 atas imbalan kepada bukan pegawai dan tenaga ahli",
    "pegawai tidak tetap": "Pajak Penghasilan Pasal 21 atas upah harian pegawai tidak tetap atau tenaga kerja lepas",
    "pajak penghasilan pasal 21": "pemotongan Pajak Penghasilan Pasal 21 atas penghasilan pegawai",
    "penghasilan sehubungan dengan pekerjaan": (
        "Pajak Penghasilan Pasal 21 atas penghasilan sehubungan dengan pekerjaan termasuk tunjangan hari raya dan bonus"
    ),
    "tarif efektif": "tarif efektif rata-rata pemotongan Pajak Penghasilan Pasal 21 bulanan dan harian",
    "penghasilan tidak kena pajak": "besarnya penghasilan tidak kena pajak menurut status kawin dan tanggungan",
    "uang pesangon": (
        "Pajak Penghasilan atas uang pesangon, uang manfaat pensiun, tunjangan hari tua dan jaminan hari tua "
        "yang dibayarkan sekaligus"
    ),
    "natura": "Pajak Penghasilan atas imbalan sehubungan dengan pekerjaan dalam bentuk natura dan kenikmatan",
    "royalti": "pemotongan Pajak Penghasilan Pasal 23 atas royalti",
    "pajak penghasilan pasal 26": "pemotongan Pajak Penghasilan Pasal 26 atas penghasilan Wajib Pajak luar negeri",
    "penghindaran pajak berganda": "penerapan Persetujuan Penghindaran Pajak Berganda dan surat keterangan domisili",
    "persewaan tanah": "Pajak Penghasilan final atas penghasilan dari persewaan tanah dan/atau bangunan",
    "pengalihan hak atas tanah": "Pajak Penghasilan final atas penghasilan dari pengalihan hak atas tanah dan/atau bangunan",
    "jasa konstruksi": "Pajak Penghasilan final atas penghasilan dari usaha jasa konstruksi",
    "bunga deposito dan tabungan": "Pajak Penghasilan final atas bunga deposito dan tabungan",
    "hadiah undian": "Pajak Penghasilan final atas hadiah undian",
    "wajib pajak badan": "tarif Pajak Penghasilan Wajib Pajak badan dalam negeri dan bentuk usaha tetap",
    "wajib pajak yang memiliki peredaran bruto tertentu": (
        "Pajak Penghasilan final atas penghasilan dari usaha Wajib Pajak yang memiliki peredaran bruto tertentu"
    ),
    "pengurangan tarif": "fasilitas pengurangan tarif Pajak Penghasilan Wajib Pajak badan dalam negeri Pasal 31E",
    "transaksi penjualan saham di bursa efek": "Pajak Penghasilan final atas transaksi penjualan saham di bursa efek",
    "dividen": (
        "dividen yang diterima Wajib Pajak orang pribadi dalam negeri dikecualikan dari objek pajak "
        "sepanjang diinvestasikan di Indonesia"
    ),
    "warisan": "warisan dan harta hibahan yang dikecualikan dari objek Pajak Penghasilan",
    "pajak penghasilan pasal 22": "pemungutan Pajak Penghasilan Pasal 22",
    "impor": "pemungutan Pajak Penghasilan Pasal 22 dan Pajak Pertambahan Nilai atas impor barang",
    "bea masuk": "bea masuk atas impor barang",
    "penyelenggara perdagangan melalui sistem elektronik": (
        "penunjukan penyelenggara perdagangan melalui sistem elektronik sebagai pemungut Pajak Penghasilan Pasal 22 "
        "atas penghasilan pedagang dalam negeri"
    ),
    "perdagangan melalui sistem elektronik": (
        "Pajak Pertambahan Nilai atas pemanfaatan jasa kena pajak dari luar Daerah Pabean melalui perdagangan "
        "melalui sistem elektronik"
    ),
    "penyerahan barang kena pajak": "Pajak Pertambahan Nilai atas penyerahan Barang Kena Pajak di dalam Daerah Pabean",
    "penyerahan jasa kena pajak": "Pajak Pertambahan Nilai atas penyerahan Jasa Kena Pajak di dalam Daerah Pabean",
    "tarif pajak pertambahan nilai": (
        "tarif Pajak Pertambahan Nilai dan dasar pengenaan pajak berupa nilai lain atas penyerahan barang kena pajak"
    ),
    "nilai lain": "dasar pengenaan pajak berupa nilai lain",
    "kawasan berikat": (
        "Pajak Pertambahan Nilai tidak dipungut atas pemasukan barang dari tempat lain dalam daerah pabean ke "
        "Kawasan Berikat"
    ),
    "tidak dipungut": "Pajak Pertambahan Nilai tidak dipungut",
    "dibebaskan dari pengenaan pajak pertambahan nilai": (
        "Pajak Pertambahan Nilai dibebaskan atas penyerahan barang dan jasa tertentu"
    ),
    "barang hasil pertanian tertentu": (
        "Pajak Pertambahan Nilai dengan besaran tertentu atas penyerahan Barang Hasil Pertanian Tertentu"
    ),
    "pengkreditan pajak masukan": "Pajak Masukan dikreditkan dengan Pajak Keluaran dalam Masa Pajak yang sama",
    "pengusaha kecil": "batasan pengusaha kecil Pajak Pertambahan Nilai dan pengukuhan Pengusaha Kena Pajak",
    "ekspor barang kena pajak": "tarif Pajak Pertambahan Nilai atas ekspor Barang Kena Pajak",
    "ekspor jasa kena pajak": "Pajak Pertambahan Nilai atas ekspor Jasa Kena Pajak",
    "pajak penjualan atas barang mewah": "Pajak Penjualan atas Barang Mewah atas penyerahan barang yang tergolong mewah",
    "bea meterai": "dokumen yang dikenai Bea Meterai dan meterai elektronik",
    "cukai": "barang kena cukai dan tarif cukai",
    "surat pemberitahuan tidak disampaikan": (
        "sanksi administrasi berupa denda apabila Surat Pemberitahuan tidak disampaikan dalam jangka waktu"
    ),
    "sanksi administrasi berupa bunga": "sanksi administrasi berupa bunga atas keterlambatan pembayaran pajak",
    "nomor induk kependudukan": "Nomor Induk Kependudukan sebagai Nomor Pokok Wajib Pajak orang pribadi",
    "coretax": "sistem inti administrasi perpajakan",
    "bukti pemotongan": "bukti pemotongan Pajak Penghasilan",
    "pajak penghasilan pasal 25": "angsuran Pajak Penghasilan Pasal 25",
    "aset kripto": "Pajak Penghasilan dan Pajak Pertambahan Nilai atas transaksi perdagangan aset kripto",
}

# Regulations that govern a topic: (regulation key, article or None). The query planner
# proposes them as soft references (Candidate.planned_match), never as regulations the user
# named, so a key that is not indexed only finds nothing. Every key here was seen in the
# tax index (evaluation datasets and retrieval traces).
TOPIC_REGULATIONS: dict[str, tuple[tuple[str, str | None], ...]] = {
    "pajak penghasilan pasal 23": (("UU:36:2008", "Pasal 23"), ("PMK:141:2015", None)),
    "bukan pegawai": (("PMK:168:2023", None), ("PP:58:2023", None)),
    "pegawai tidak tetap": (("PMK:168:2023", None), ("PP:58:2023", None)),
    "pajak penghasilan pasal 21": (("PP:58:2023", None), ("PMK:168:2023", None)),
    "penghasilan sehubungan dengan pekerjaan": (("PP:58:2023", None), ("PMK:168:2023", None)),
    "tarif efektif": (("PP:58:2023", None), ("PMK:168:2023", None)),
    "penghasilan tidak kena pajak": (("PMK:101:2016", None), ("UU:36:2008", "Pasal 7")),
    "lapisan penghasilan kena pajak": (("UU:7:2021", None), ("UU:36:2008", "Pasal 17")),
    "uang pesangon": (("PP:68:2009", None),),
    "natura": (("PMK:66:2023", None),),
    "royalti": (("UU:36:2008", "Pasal 23"),),
    "pajak penghasilan pasal 26": (("UU:36:2008", "Pasal 26"),),
    "penghindaran pajak berganda": (("PER-DJP:25:2018", None),),
    "persewaan tanah": (("PP:34:2017", None), ("PP:29:1996", None)),
    "pengalihan hak atas tanah": (("PP:34:2016", None),),
    "jasa konstruksi": (("PP:9:2022", None), ("PP:51:2008", None)),
    "bunga deposito dan tabungan": (("PP:131:2000", None),),
    "wajib pajak badan": (("UU:36:2008", "Pasal 17"), ("UU:7:2021", None)),
    "wajib pajak yang memiliki peredaran bruto tertentu": (
        ("PP:55:2022", None), ("PP:20:2026", None), ("PMK:164:2023", None),
    ),
    "pengurangan tarif": (("UU:36:2008", "Pasal 31E"),),
    "transaksi penjualan saham di bursa efek": (("PMK:81:2024", "Pasal 244"),),
    "dividen": (("PMK:18:2021", None), ("UU:6:2023", None)),
    "pajak penghasilan pasal 22": (("UU:36:2008", "Pasal 22"),),
    "impor": (("PMK:51:2025", None), ("UU:36:2008", "Pasal 22"), ("UU:42:2009", None)),
    "penyelenggara perdagangan melalui sistem elektronik": (("PMK:37:2025", None),),
    "perdagangan melalui sistem elektronik": (("PMK:81:2024", None), ("UU:2:2020", None)),
    "penyerahan barang kena pajak": (("UU:42:2009", None), ("PMK:131:2024", None)),
    "penyerahan jasa kena pajak": (("UU:42:2009", None), ("PMK:131:2024", None)),
    "tarif pajak pertambahan nilai": (("PMK:131:2024", None), ("UU:7:2021", None)),
    "nilai lain": (("PMK:131:2024", None),),
    "kawasan berikat": (("PMK:131:2018", None), ("PMK:65:2021", None), ("PP:85:2015", None), ("PP:32:2009", None)),
    "tidak dipungut": (("UU:42:2009", "Pasal 16B"),),
    "dibebaskan dari pengenaan pajak pertambahan nilai": (("PP:49:2022", None), ("UU:42:2009", "Pasal 16B")),
    "barang hasil pertanian tertentu": (("PMK:64:2022", None),),
    "pengkreditan pajak masukan": (("UU:42:2009", "Pasal 9"),),
    "pengusaha kecil": (("PMK:197:2013", None),),
    "ekspor barang kena pajak": (("UU:42:2009", "Pasal 7"),),
    "ekspor jasa kena pajak": (("PMK:32:2019", None), ("UU:42:2009", "Pasal 7")),
    "bea meterai": (("UU:10:2020", None),),
    "surat pemberitahuan tidak disampaikan": (("UU:28:2007", "Pasal 7"),),
    "sanksi administrasi berupa bunga": (("UU:28:2007", "Pasal 9"), ("UU:6:2023", None)),
    "nomor induk kependudukan": (("PMK:112:2022", None), ("PMK:136:2023", None), ("PER-DJP:6:2024", None)),
    "coretax": (("PMK:81:2024", None),),
    "aset kripto": (("PMK:50:2025", None),),
    "keberatan": (("UU:28:2007", "Pasal 25"),),
    "banding": (("UU:28:2007", "Pasal 27"),),
    "faktur pajak": (("UU:42:2009", "Pasal 13"), ("PMK:81:2024", None)),
}


@functools.lru_cache
def synonyms_for(domain: str) -> dict[str, tuple[str, ...]]:
    """SYNONYMS plus the domain's own vocabulary (variants of a shared canonical are merged)."""
    merged = dict(SYNONYMS)
    for canonical, variants in DOMAIN_SYNONYMS.get(domain, {}).items():
        merged[canonical] = tuple(dict.fromkeys((*merged.get(canonical, ()), *variants)))
    return merged


def searchable(term: str) -> bool:
    """A variant worth searching the regulations for (not slang, a brand or a word pair)."""
    return term not in TRIGGER_ONLY and "+" not in term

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

# Terms that strongly suggest a domain: they route a question asked without a domain
# (retrieval.service.rank_domains) and hint a switch. Keep words out that also belong to the
# other domain's questions ("bunga", "deposito", "saham", "PMK", "pelaporan", "bank" alone).
DOMAIN_HINTS: dict[str, tuple[str, ...]] = {
    "tax": (
        "pajak", "ppn", "pph", "ppnbm", "pbb", "bphtb", "meterai", "materai", "npwp", "spt",
        "faktur", "djp", "wajib pajak", "tax", "kup", "restitusi", "coretax", "gaji", "ptkp", "pph 21",
        "pph badan", "pajak masukan", "pajak keluaran", "kena pajak", "tarif pajak",
        "dipotong", "memotong", "motong", "pemotongan", "bukti potong", "dipungut", "memungut", "mungut",
        "pemungutan", "pemungut", "bea", "cukai", "pabean", "kepabeanan", "impor", "ekspor", "kawasan berikat",
        "jasa kena pajak", "barang kena pajak", "pkp", "surat pemberitahuan", "dividen", "pesangon", "thr",
        "natura", "royalti", "bupot", "efaktur",
    ),
    "finance": (
        "ojk", "bank indonesia", "pojk", "pbi", "padg", "seojk", "perbankan", "kredit",
        "asuransi", "pasar modal", "sistem pembayaran", "fintech", "pinjol", "bpr", "lpbbti",
        "otoritas jasa keuangan", "bank umum", "bank perekonomian rakyat", "bank syariah", "unit usaha syariah",
        "bprs", "commercial bank", "commercial banks", "banking", "lembaga penjamin", "penjaminan",
        "pencucian uang", "pendanaan terorisme", "modal minimum", "likuiditas", "lembaga jasa keuangan",
        "perusahaan pembiayaan", "multifinance", "dana pensiun", "uang elektronik", "qris", "paylater",
        "p2p lending", "fintech lending", "lindung nilai", "valuta asing", "operasi moneter", "manajemen risiko",
        "tata kelola",
    ),
}

# Words found in nearly every text of a domain (or only amount units there): kept inside
# topic phrases, never used as single-word concepts, which would make any chunk "relevant".
# Matched by lexeme, so "perpajakan" and "pajaknya" count as "pajak".
DOMAIN_GENERIC_WORDS: dict[str, frozenset[str]] = {
    "tax": frozenset({"pajak", "perpajakan", "kena", "dikenakan", "dikenai", "rupiah"}),
    # "Otoritas Jasa Keuangan", "lembaga jasa keuangan"; in tax "jasa" is what is taxed (PPh 23, PPN).
    "finance": frozenset({"jasa"}),
}

# Legal boilerplate present in most regulatory chunks of a domain: useless as a *required*
# keyword term (matched as written, with clitics: "ketentuan" is not "tertentu").
_LEGAL_BOILERPLATE = """ketentuan pasal ayat huruf angka peraturan wajib kewajiban indonesia nomor tahun
    pihak dilakukan melakukan termasuk sesuai dapat terhadap""".split()
DOMAIN_COMMON_WORDS: dict[str, frozenset[str]] = {
    "tax": frozenset(_LEGAL_BOILERPLATE + "menteri keuangan direktur jenderal umum".split()),
    "finance": frozenset(_LEGAL_BOILERPLATE + "bank umum otoritas keuangan lembaga jasa".split()),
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
