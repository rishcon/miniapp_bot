"""team home cities for travel distance

Revision ID: e7b3d2f1a9c4
Revises: d4a1c9e7b2f3
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e7b3d2f1a9c4"
down_revision: Union[str, Sequence[str], None] = "d4a1c9e7b2f3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "team_places",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("sport", sa.String(20), nullable=False),
        sa.Column("name_key", sa.String(200), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("city", sa.String(200)),
        sa.Column("country_code", sa.String(10)),
        sa.Column("latitude", sa.Numeric(9, 5)),
        sa.Column("longitude", sa.Numeric(9, 5)),
        sa.Column("status", sa.String(16), nullable=False, server_default="ok"),
        sa.Column("source", sa.String(40), nullable=False, server_default="openai"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("sport", "name_key"),
    )
    op.create_index("ix_team_places_name_key", "team_places", ["name_key"])


def downgrade() -> None:
    op.drop_index("ix_team_places_name_key", table_name="team_places")
    op.drop_table("team_places")
