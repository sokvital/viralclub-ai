"""Начальная схема MVP.

Revision ID: 20261212_0001
"""
from alembic import op

from app.models import Base

revision = "20261212_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.create_all(op.get_bind())


def downgrade() -> None:
    Base.metadata.drop_all(op.get_bind())
