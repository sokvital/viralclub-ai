"""Сохраняет ежедневный список моделей OpenRouter.

Revision ID: 20261214_0006
"""
from alembic import op
import sqlalchemy as sa

revision = "20261214_0006"
down_revision = "20261214_0005"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "ai_model_catalog_cache" not in sa.inspect(op.get_bind()).get_table_names():
        op.create_table(
            "ai_model_catalog_cache",
            sa.Column("cache_day", sa.String(length=10), primary_key=True),
            sa.Column("model_ids_json", sa.Text(), nullable=False),
            sa.Column("fetched_at", sa.DateTime(), nullable=False),
        )


def downgrade() -> None:
    op.drop_table("ai_model_catalog_cache")
