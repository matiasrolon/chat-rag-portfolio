"""Crear tablas iniciales ip_rate_limits y chat_audit_logs

Revision ID: 0001_initial
Revises:
Create Date: 2026-12-16 12:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# Identificadores de revisión utilizados por Alembic
revision: str = "0001_initial"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Crea las tablas iniciales de rate limiting por IP y auditoría de tokens."""
    op.create_table(
        "ip_rate_limits",
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("request_count", sa.Integer(), nullable=False),
        sa.Column("tokens_used", sa.Integer(), nullable=False),
        sa.Column("window_start", sa.DateTime(), nullable=False),
        sa.Column("last_request_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("ip_address"),
    )

    op.create_table(
        "chat_audit_logs",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False),
        sa.Column("completion_tokens", sa.Integer(), nullable=False),
        sa.Column("total_tokens", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_chat_audit_logs_created_at"),
        "chat_audit_logs",
        ["created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_chat_audit_logs_ip_address"),
        "chat_audit_logs",
        ["ip_address"],
        unique=False,
    )


def downgrade() -> None:
    """Elimina las tablas iniciales de auditoría y rate limiting."""
    op.drop_index(op.f("ix_chat_audit_logs_ip_address"), table_name="chat_audit_logs")
    op.drop_index(op.f("ix_chat_audit_logs_created_at"), table_name="chat_audit_logs")
    op.drop_table("chat_audit_logs")
    op.drop_table("ip_rate_limits")
