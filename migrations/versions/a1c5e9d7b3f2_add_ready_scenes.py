"""add ready-made scenes: conversations.scene and app_settings

Revision ID: a1c5e9d7b3f2
Revises: e29a4b0c8d97
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1c5e9d7b3f2"
down_revision: Union[str, Sequence[str], None] = "e29a4b0c8d97"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("conversations", sa.Column("scene", sa.String(length=19), nullable=True))
    op.create_table(
        "app_settings",
        sa.Column("key", sa.String(length=50), primary_key=True),
        sa.Column("value", sa.String(length=100), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("app_settings")
    op.drop_column("conversations", "scene")
