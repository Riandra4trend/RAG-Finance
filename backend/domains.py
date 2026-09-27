"""Knowledge domains.

A domain scopes retrieval: a question asked in the Tax domain is answered only from
tax sources. New domains (e.g. insurance, capital markets) are added here and by
assigning sources to them - retrieval, prompts and the UI pick them up automatically.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Domain:
    key: str
    label: str
    short_label: str
    description: str
    suggested_questions: tuple[str, ...] = field(default_factory=tuple)


DOMAINS: dict[str, Domain] = {
    "finance": Domain(
        key="finance",
        label="Finance / Keuangan",
        short_label="Keuangan",
        description="Bank Indonesia, OJK and SIKePO regulations: banking, payments, capital markets, IKNB, governance.",
        suggested_questions=(
            "Apa kewajiban bank umum terkait penerapan manajemen risiko teknologi informasi?",
            "Apa ketentuan OJK mengenai pelindungan konsumen dan masyarakat di sektor jasa keuangan?",
            "Apa sanksi bagi Lembaga Penjamin yang terlambat menyampaikan laporan berkala?",
            "Bagaimana ketentuan Bank Indonesia mengenai transaksi swap lindung nilai?",
        ),
    ),
    "tax": Domain(
        key="tax",
        label="Tax / Perpajakan",
        short_label="Perpajakan",
        description="DJP and Ministry of Finance tax regulations: KUP, PPh, PPN, PBB, BPHTB, Bea Meterai.",
        suggested_questions=(
            "Bagaimana perlakuan PPN atas penyerahan jasa digital dari luar negeri?",
            "Apa dasar hukum pengenaan pajak minimum global di Indonesia?",
            "Kapan batas waktu penyampaian SPT Masa PPN?",
            "Apa sanksi administratif atas keterlambatan pembayaran pajak?",
        ),
    ),
}


def get_domain(key: str) -> Domain:
    if key not in DOMAINS:
        raise KeyError(f"Unknown domain '{key}'")
    return DOMAINS[key]
