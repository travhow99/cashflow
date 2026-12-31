"""goals / sinking funds and budget rollover

Revision ID: b8f3c6a1d472
Revises: a4d8e1b9c205
Create Date: 2026-12-13 10:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = 'b8f3c6a1d472'
down_revision: Union[str, Sequence[str], None] = 'a4d8e1b9c205'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column('budgets', sa.Column('rollover', sa.Boolean(), nullable=False, server_default='0'))
    op.add_column('budgets', sa.Column('rollover_from', sa.Date(), nullable=True))
    op.create_table('goals',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('account_id', sa.Integer(), nullable=False),
    sa.Column('monthly_cents', sa.Integer(), nullable=False),
    sa.Column('contribute_day', sa.Integer(), nullable=False),
    sa.Column('target_cents', sa.Integer(), nullable=True),
    sa.Column('due_date', sa.Date(), nullable=True),
    sa.Column('balance_cents', sa.Integer(), nullable=False),
    sa.Column('behind_cents', sa.Integer(), nullable=False),
    sa.Column('last_contrib_month', sa.String(length=7), nullable=True),
    sa.Column('shared', sa.Boolean(), nullable=False),
    sa.Column('owner', sa.String(length=8), nullable=False),
    sa.Column('is_archived', sa.Boolean(), nullable=False),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.ForeignKeyConstraint(['account_id'], ['accounts.id']),
    sa.PrimaryKeyConstraint('id'))
    op.create_table('goal_entries',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('goal_id', sa.Integer(), nullable=False),
    sa.Column('date', sa.Date(), nullable=False),
    sa.Column('amount_cents', sa.Integer(), nullable=False),
    sa.Column('kind', sa.String(length=12), nullable=False),
    sa.Column('note', sa.String(length=200), nullable=True),
    sa.ForeignKeyConstraint(['goal_id'], ['goals.id']),
    sa.PrimaryKeyConstraint('id'))
    op.create_index(op.f('ix_goal_entries_goal_id'), 'goal_entries', ['goal_id'])


def downgrade() -> None:
    op.drop_index(op.f('ix_goal_entries_goal_id'), table_name='goal_entries')
    op.drop_table('goal_entries')
    op.drop_table('goals')
    op.drop_column('budgets', 'rollover_from')
    op.drop_column('budgets', 'rollover')
