"""Добавляет ключевые слова для генерации постов.

Revision ID: 20261214_0004
"""
from alembic import op
import sqlalchemy as sa

revision = "20261214_0004"
down_revision = "20261214_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("content_settings")}
    if "keywords" not in columns:
        with op.batch_alter_table("content_settings") as batch:
            batch.add_column(sa.Column(
                "keywords", sa.String(length=500), nullable=False,
                server_default="MBTI, выбор профессии, университет, специальность",
            ))


def downgrade() -> None:
    with op.batch_alter_table("content_settings") as batch:
        batch.drop_column("keywords")
