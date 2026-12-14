"""Расширить Telegram ID до BIGINT для супергрупп вида -100….

Revision ID: 20261214_0008
Revises: 20261214_0007
"""

from alembic import op
import sqlalchemy as sa


revision = "20261214_0008"
down_revision = "20261214_0007"
branch_labels = None
depends_on = None


TELEGRAM_ID_COLUMNS = (
    ("entrepreneurs", "telegram_user_id"),
    ("telegram_groups", "telegram_chat_id"),
    ("consents", "telegram_user_id"),
    ("customer_profiles", "telegram_user_id"),
    ("membership_events", "telegram_update_id"),
    ("membership_events", "telegram_user_id"),
    ("first_memberships", "telegram_user_id"),
    ("referral_rewards", "invitee_telegram_user_id"),
    ("outbox_messages", "telegram_user_id"),
)


def upgrade() -> None:
    """Преобразует ID без потери значений; SQLite совместим без отдельного ALTER."""
    if op.get_bind().dialect.name != "postgresql":
        return
    for table_name, column_name in TELEGRAM_ID_COLUMNS:
        op.alter_column(
            table_name,
            column_name,
            existing_type=sa.Integer(),
            type_=sa.BigInteger(),
            postgresql_using=f"{column_name}::BIGINT",
        )


def downgrade() -> None:
    """Возврат к INTEGER возможен только при отсутствии больших значений."""
    if op.get_bind().dialect.name != "postgresql":
        return
    for table_name, column_name in TELEGRAM_ID_COLUMNS:
        op.alter_column(
            table_name,
            column_name,
            existing_type=sa.BigInteger(),
            type_=sa.Integer(),
            postgresql_using=f"{column_name}::INTEGER",
        )
