"""access grants managed from the app

Revision ID: d4a1c9e7b2f3
Revises: b7e2c4d1f9a0
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4a1c9e7b2f3"
down_revision: Union[str, Sequence[str], None] = "b7e2c4d1f9a0"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "access_grants",
        sa.Column("telegram_id", sa.Integer(), primary_key=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        sa.Column("name", sa.String(255)),
        sa.Column("username", sa.String(255)),
        sa.Column("added_by", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_access_grants_status", "access_grants", ["status"])


def downgrade() -> None:
    op.drop_index("ix_access_grants_status", table_name="access_grants")
    op.drop_table("access_grants")
