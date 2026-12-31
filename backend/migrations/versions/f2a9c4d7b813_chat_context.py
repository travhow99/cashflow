"""chat context size

Revision ID: f2a9c4d7b813
Revises: e1f4a8c2b6d5
Create Date: 2026-12-12 19:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'f2a9c4d7b813'
down_revision: Union[str, Sequence[str], None] = 'e1f4a8c2b6d5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('chat_conversations', sa.Column('context_tokens', sa.Integer(), nullable=False, server_default='0'))


def downgrade() -> None:
    op.drop_column('chat_conversations', 'context_tokens')
