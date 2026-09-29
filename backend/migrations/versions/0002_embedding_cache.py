"""Embedding cache: vectors kept per request until their document is indexed.

Revision ID: 0002
Revises: 0001
Create Date: 2026-09-27 16:00:00.000000+00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = '0002'
down_revision: str | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('embedding_cache',
    sa.Column('model_key', sa.String(length=255), nullable=False),
    sa.Column('content_hash', sa.String(length=64), nullable=False),
    sa.Column('embedding', Vector(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    sa.PrimaryKeyConstraint('model_key', 'content_hash', name=op.f('pk_embedding_cache'))
    )


def downgrade() -> None:
    op.drop_table('embedding_cache')
