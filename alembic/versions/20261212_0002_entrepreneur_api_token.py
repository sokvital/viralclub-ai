"""Добавляет ключ API предпринимателя.

Revision ID: 20261212_0002
"""
from alembic import op
import sqlalchemy as sa

revision = "20261212_0002"
down_revision = "20261212_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("entrepreneurs")}
    if "api_token_hash" not in columns:
        with op.batch_alter_table("entrepreneurs") as batch:
            batch.add_column(sa.Column("api_token_hash", sa.String(length=64), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("entrepreneurs") as batch:
        batch.drop_column("api_token_hash")
