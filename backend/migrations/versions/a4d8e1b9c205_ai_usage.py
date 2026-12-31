"""per-call AI usage log

Revision ID: a4d8e1b9c205
Revises: f2a9c4d7b813
Create Date: 2026-12-12 20:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'a4d8e1b9c205'
down_revision: Union[str, Sequence[str], None] = 'f2a9c4d7b813'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('ai_usage',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('ts', sa.DateTime(), nullable=False),
    sa.Column('viewer', sa.String(length=8), nullable=False),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('cost_usd', sa.Float(), nullable=False),
    sa.Column('u5', sa.Float(), nullable=True),
    sa.Column('r5', sa.Integer(), nullable=True),
    sa.Column('u7', sa.Float(), nullable=True),
    sa.Column('r7', sa.Integer(), nullable=True),
    sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_ai_usage_ts'), 'ai_usage', ['ts'])


def downgrade() -> None:
    op.drop_index(op.f('ix_ai_usage_ts'), table_name='ai_usage')
    op.drop_table('ai_usage')
