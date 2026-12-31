"""account owners, per-viewer AI reports, chat history scoped by person

Revision ID: c7e2a5f1d390
Revises: b3c1d9e4a7f2
Create Date: 2026-12-12 17:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'c7e2a5f1d390'
down_revision: Union[str, Sequence[str], None] = 'b3c1d9e4a7f2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('accounts', sa.Column('owner', sa.String(length=4), nullable=True))
    op.add_column('ai_reports', sa.Column('viewer', sa.String(length=4), nullable=True))
    op.execute("UPDATE ai_reports SET viewer = 'p1'")  # everything so far was generated on the Mac
    op.execute("UPDATE chat_conversations SET device_id = 'p1-' || device_id WHERE device_id NOT LIKE 'p_-%'")


def downgrade() -> None:
    op.drop_column('ai_reports', 'viewer')
    op.drop_column('accounts', 'owner')
