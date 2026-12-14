"""Хранить метки времени PostgreSQL в UTC с информацией о часовом поясе.

Revision ID: 20261214_0007
Revises: 20261214_0006
"""

from alembic import op
import sqlalchemy as sa


revision = "20261214_0007"
down_revision = "20261214_0006"
branch_labels = None
depends_on = None


TIMESTAMP_COLUMNS = (
    ("entrepreneurs", "created_at"),
    ("telegram_groups", "connected_at"),
    ("consents", "accepted_at"),
    ("consents", "revoked_at"),
    ("referral_links", "created_at"),
    ("referral_links", "revoked_at"),
    ("membership_events", "occurred_at"),
    ("first_memberships", "joined_at"),
    ("referral_rewards", "created_at"),
    ("outbox_messages", "created_at"),
    ("outbox_messages", "sent_at"),
    ("content_settings", "updated_at"),
    ("content_publications", "published_at"),
    ("ai_model_catalog_cache", "fetched_at"),
)


def upgrade() -> None:
    """Переводит существующие PostgreSQL-значения из UTC без TZ в TIMESTAMPTZ."""
    if op.get_bind().dialect.name != "postgresql":
        # SQLite не хранит тип часового пояса отдельно и совместим с aware datetime.
        return
    for table_name, column_name in TIMESTAMP_COLUMNS:
        op.alter_column(
            table_name,
            column_name,
            existing_type=sa.DateTime(),
            type_=sa.DateTime(timezone=True),
            postgresql_using=f"{column_name} AT TIME ZONE 'UTC'",
        )


def downgrade() -> None:
    """Возвращает прежний тип, не меняя момент времени."""
    if op.get_bind().dialect.name != "postgresql":
        return
    for table_name, column_name in TIMESTAMP_COLUMNS:
        op.alter_column(
            table_name,
            column_name,
            existing_type=sa.DateTime(timezone=True),
            type_=sa.DateTime(),
            postgresql_using=f"{column_name} AT TIME ZONE 'UTC'",
        )
