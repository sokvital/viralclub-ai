"""Разрешает сохранять полный длинный текст публикации.

Revision ID: 20261214_0005
"""
from alembic import op
import sqlalchemy as sa

revision = "20261214_0005"
down_revision = "20261214_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("content_publications") as batch:
        batch.alter_column("content", existing_type=sa.String(length=4500), type_=sa.Text())


def downgrade() -> None:
    with op.batch_alter_table("content_publications") as batch:
        batch.alter_column("content", existing_type=sa.Text(), type_=sa.String(length=4500))
