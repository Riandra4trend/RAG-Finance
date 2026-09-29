"""Drop the uploading administrator's email from ``documents.status_basis``.

The status basis is shown to every user and in chat citations; the email stays in the
admin-only ``tags.uploaded_by``.

Revision ID: 0003
Revises: 0002
Create Date: 2026-09-28 01:00:00.000000+00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = '0003'
down_revision: str | None = '0002'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# "Ditetapkan oleh pengunggah (admin@example.com)[ (salinan dari sumber lain)]"
REDACT_UPLOADER_EMAIL = (
    "UPDATE documents SET status_basis = regexp_replace(status_basis, "
    "'^Ditetapkan oleh pengunggah \\([^()]*@[^()]*\\)', 'Ditetapkan oleh pengunggah (administrator)') "
    "WHERE starts_with(status_basis, 'Ditetapkan oleh pengunggah (')"
)


def upgrade() -> None:
    op.execute(REDACT_UPLOADER_EMAIL)


def downgrade() -> None:
    pass  # nothing to restore: the email is still in tags.uploaded_by
