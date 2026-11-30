"""pick checks (AI web research before build)

Revision ID: b7e2c4d1f9a0
Revises: 69e94715fba5
Create Date: 2026-11-30 23:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = 'b7e2c4d1f9a0'
down_revision: Union[str, Sequence[str], None] = '69e94715fba5'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table('pick_checks',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('match_id', sa.String(length=80), nullable=False),
    sa.Column('selection_key', sa.String(length=120), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('verdict', sa.String(length=10), nullable=False),
    sa.Column('reasons', sa.JSON(), nullable=False),
    sa.Column('findings', sa.JSON(), nullable=False),
    sa.Column('dropped', sa.JSON(), nullable=False),
    sa.Column('flags', sa.JSON(), nullable=False),
    sa.Column('sources', sa.JSON(), nullable=False),
    sa.Column('model', sa.String(length=80), nullable=True),
    sa.Column('problems', sa.JSON(), nullable=False),
    sa.Column('input_tokens', sa.Integer(), nullable=True),
    sa.Column('output_tokens', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
    sa.ForeignKeyConstraint(['match_id'], ['matches.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id')
    )
    with op.batch_alter_table('pick_checks', schema=None) as batch_op:
        batch_op.create_index(batch_op.f('ix_pick_checks_match_id'), ['match_id'], unique=False)
        batch_op.create_index(batch_op.f('ix_pick_checks_created_at'), ['created_at'], unique=False)


def downgrade() -> None:
    with op.batch_alter_table('pick_checks', schema=None) as batch_op:
        batch_op.drop_index(batch_op.f('ix_pick_checks_created_at'))
        batch_op.drop_index(batch_op.f('ix_pick_checks_match_id'))
    op.drop_table('pick_checks')
