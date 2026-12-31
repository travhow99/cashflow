"""rules.split_json: auto-split by percent

Revision ID: e1f4a8c2b6d5
Revises: c7e2a5f1d390
Create Date: 2026-12-12 18:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'e1f4a8c2b6d5'
down_revision: Union[str, Sequence[str], None] = 'c7e2a5f1d390'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('rules', sa.Column('split_json', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('rules', 'split_json')
