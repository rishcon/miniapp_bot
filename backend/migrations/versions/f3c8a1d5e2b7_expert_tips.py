"""expert tips from prediction sites

Revision ID: f3c8a1d5e2b7
Revises: e7b3d2f1a9c4
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f3c8a1d5e2b7"
down_revision: Union[str, Sequence[str], None] = "e7b3d2f1a9c4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "expert_tips",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("site", sa.String(30), nullable=False),
        sa.Column("external_id", sa.String(160), nullable=False),
        sa.Column("sport", sa.String(20)),
        sa.Column("home", sa.String(200), nullable=False),
        sa.Column("away", sa.String(200), nullable=False),
        sa.Column("tournament", sa.String(200), nullable=False, server_default=""),
        sa.Column("start_time", sa.DateTime(timezone=True)),
        sa.Column("author", sa.String(120), nullable=False, server_default=""),
        sa.Column("author_role", sa.String(40), nullable=False, server_default=""),
        sa.Column("author_stats", sa.JSON(), nullable=False),
        sa.Column("pick_raw", sa.String(300), nullable=False),
        sa.Column("selection", sa.JSON()),
        sa.Column("odds", sa.Numeric(8, 3)),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("url", sa.String(500), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("match_id", sa.String(80), sa.ForeignKey("matches.id", ondelete="SET NULL")),
        sa.Column("result", sa.String(16), nullable=False, server_default="pending"),
        sa.Column("settled_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("site", "external_id"),
    )
    op.create_index("ix_expert_tips_site", "expert_tips", ["site"])
    op.create_index("ix_expert_tips_start_time", "expert_tips", ["start_time"])
    op.create_index("ix_expert_tips_match_id", "expert_tips", ["match_id"])


def downgrade() -> None:
    op.drop_index("ix_expert_tips_match_id", table_name="expert_tips")
    op.drop_index("ix_expert_tips_start_time", table_name="expert_tips")
    op.drop_index("ix_expert_tips_site", table_name="expert_tips")
    op.drop_table("expert_tips")
