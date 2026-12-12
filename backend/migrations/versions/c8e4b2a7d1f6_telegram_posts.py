"""telegram posts of tipster channels

Revision ID: c8e4b2a7d1f6
Revises: a6d2f9c4b1e8
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c8e4b2a7d1f6"
down_revision: Union[str, Sequence[str], None] = "a6d2f9c4b1e8"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "telegram_posts",
        sa.Column("id", sa.String(60), primary_key=True),
        sa.Column("channel", sa.String(200), nullable=False, server_default=""),
        sa.Column("channel_ref", sa.String(200), nullable=False),
        sa.Column("url", sa.String(300), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("text", sa.Text(), nullable=False, server_default=""),
        sa.Column("image_path", sa.String(300)),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("picks", sa.JSON()),
        sa.Column("error", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_telegram_posts_channel_ref", "telegram_posts", ["channel_ref"])
    op.create_index("ix_telegram_posts_published_at", "telegram_posts", ["published_at"])
    op.create_index("ix_telegram_posts_status", "telegram_posts", ["status"])


def downgrade() -> None:
    op.drop_table("telegram_posts")
