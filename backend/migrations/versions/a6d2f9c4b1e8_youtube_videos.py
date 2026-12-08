"""youtube videos with expert picks; extra for AI verdicts

Revision ID: a6d2f9c4b1e8
Revises: f3c8a1d5e2b7
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a6d2f9c4b1e8"
down_revision: Union[str, Sequence[str], None] = "f3c8a1d5e2b7"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("expert_tips", sa.Column("extra", sa.JSON()))
    op.create_table(
        "youtube_videos",
        sa.Column("id", sa.String(20), primary_key=True),
        sa.Column("channel", sa.String(200), nullable=False, server_default=""),
        sa.Column("channel_handle", sa.String(120), nullable=False),
        sa.Column("title", sa.String(300), nullable=False, server_default=""),
        sa.Column("published_at", sa.DateTime(timezone=True)),
        sa.Column("duration", sa.Integer()),
        sa.Column("lang", sa.String(16)),
        sa.Column("transcript", sa.Text(), nullable=False, server_default=""),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("picks", sa.JSON()),
        sa.Column("error", sa.String(500)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_youtube_videos_channel_handle", "youtube_videos", ["channel_handle"])
    op.create_index("ix_youtube_videos_published_at", "youtube_videos", ["published_at"])
    op.create_index("ix_youtube_videos_status", "youtube_videos", ["status"])


def downgrade() -> None:
    op.drop_index("ix_youtube_videos_status", table_name="youtube_videos")
    op.drop_index("ix_youtube_videos_published_at", table_name="youtube_videos")
    op.drop_index("ix_youtube_videos_channel_handle", table_name="youtube_videos")
    op.drop_table("youtube_videos")
    with op.batch_alter_table("expert_tips") as b:
        b.drop_column("extra")
