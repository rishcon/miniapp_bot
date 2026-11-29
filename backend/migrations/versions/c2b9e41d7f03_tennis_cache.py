"""tennis cache tables

Revision ID: c2b9e41d7f03
Revises: a0836ea87ebb
Create Date: 2026-11-29 16:20:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'c2b9e41d7f03'
down_revision: Union[str, Sequence[str], None] = 'a0836ea87ebb'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        'tennis_player_cache',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('tour', sa.String(length=10), nullable=False),
        sa.Column('external_id', sa.String(length=40), nullable=False),
        sa.Column('name', sa.String(length=200), nullable=False),
        sa.Column('country_code', sa.String(length=10), nullable=True),
        sa.Column('profile', sa.JSON(), nullable=True),
        sa.Column('surface_summary', sa.JSON(), nullable=True),
        sa.Column('recent_matches', sa.JSON(), nullable=True),
        sa.Column('profile_fetched_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('history_fetched_at', sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tour', 'external_id'),
    )
    op.create_table(
        'tennis_ranking_cache',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('tour', sa.String(length=10), nullable=False),
        sa.Column('group', sa.String(length=20), nullable=False),
        sa.Column('race', sa.Boolean(), nullable=False),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('points', sa.Integer(), nullable=False),
        sa.Column('player_id', sa.String(length=40), nullable=False),
        sa.Column('player_name', sa.String(length=200), nullable=False),
        sa.Column('country', sa.String(length=100), nullable=True),
        sa.Column('country_code', sa.String(length=10), nullable=True),
        sa.Column('ranking_date', sa.String(length=40), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('tour', 'group', 'race', 'player_id'),
    )
    op.create_index(op.f('ix_tennis_ranking_cache_position'), 'tennis_ranking_cache', ['position'], unique=False)
    op.create_index(op.f('ix_tennis_ranking_cache_tour'), 'tennis_ranking_cache', ['tour'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_tennis_ranking_cache_tour'), table_name='tennis_ranking_cache')
    op.drop_index(op.f('ix_tennis_ranking_cache_position'), table_name='tennis_ranking_cache')
    op.drop_table('tennis_ranking_cache')
    op.drop_table('tennis_player_cache')
