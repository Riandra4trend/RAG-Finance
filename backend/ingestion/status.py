"""Regulation status vocabulary.

A status is only ever set from an explicit statement: the official source's own status
field (BI JDIH "Berlaku", DJP "Aktif"/"Dicabut", SIKePO's list of applicable
provisions) or a revocation clause in another regulation's text. The publication date
alone never makes a document "current".
"""

ACTIVE = "active"
INACTIVE = "inactive"
REVOKED = "revoked"
UNKNOWN = "unknown"

ALL_STATUSES = (ACTIVE, INACTIVE, REVOKED, UNKNOWN)

LABELS_ID = {
    ACTIVE: "Berlaku",
    INACTIVE: "Tidak berlaku",
    REVOKED: "Dicabut",
    UNKNOWN: "Status belum terverifikasi",
}


def label(status: str | None) -> str:
    return LABELS_ID.get(status or UNKNOWN, LABELS_ID[UNKNOWN])


def is_historical(status: str | None) -> bool:
    return status in {INACTIVE, REVOKED}
