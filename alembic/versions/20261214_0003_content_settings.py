"""Добавляет настраиваемый AI-контент для групп.

Revision ID: 20261214_0003
"""
from alembic import op
import sqlalchemy as sa

revision = "20261214_0003"
down_revision = "20261212_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "content_settings" not in tables:
        op.create_table(
            "content_settings",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("group_id", sa.String(length=36), sa.ForeignKey("telegram_groups.id"), nullable=False, unique=True),
            sa.Column("is_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("posts_per_day", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("first_publish_hour", sa.Integer(), nullable=False, server_default="10"),
            sa.Column("post_max_chars", sa.Integer(), nullable=False, server_default="1200"),
            sa.Column("prompt", sa.String(length=4000), nullable=False),
            sa.Column("promoted_resource", sa.String(length=128), nullable=False, server_default="@MBTI_testing_bot"),
            sa.Column("updated_at", sa.DateTime(), nullable=False),
            sa.CheckConstraint("posts_per_day >= 1 AND posts_per_day <= 6"),
            sa.CheckConstraint("first_publish_hour >= 0 AND first_publish_hour <= 23"),
            sa.CheckConstraint("post_max_chars >= 300 AND post_max_chars <= 4000"),
        )
    if "content_publications" not in tables:
        op.create_table(
            "content_publications",
            sa.Column("id", sa.String(length=36), primary_key=True),
            sa.Column("group_id", sa.String(length=36), sa.ForeignKey("telegram_groups.id"), nullable=False),
            sa.Column("slot_key", sa.String(length=32), nullable=False),
            sa.Column("model", sa.String(length=255), nullable=False),
            sa.Column("content", sa.String(length=4500), nullable=False),
            sa.Column("published_at", sa.DateTime(), nullable=False),
            sa.UniqueConstraint("group_id", "slot_key"),
        )


def downgrade() -> None:
    op.drop_table("content_publications")
    op.drop_table("content_settings")
