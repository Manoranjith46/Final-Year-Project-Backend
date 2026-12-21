"""Add password_reset_tokens table for Phase 4 password recovery.

Revision ID: 0002_password_reset_tokens
Revises: 0001_initial_schema
Create Date: 2026-12-20

Stores SHA-256 token digests only (never plaintext reset tokens).
Does NOT rewrite historical migration 0001_initial_schema.
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0002_password_reset_tokens"
down_revision: str | Sequence[str] | None = "0001_initial_schema"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create ``password_reset_tokens`` table and lookup index."""
    op.execute(
        """
        CREATE TABLE password_reset_tokens (
            user_id UUID NOT NULL,
            token_digest VARCHAR(64) NOT NULL,
            expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
            consumed_at TIMESTAMP WITH TIME ZONE,
            id UUID NOT NULL,
            created_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL,
            CONSTRAINT pk_password_reset_tokens PRIMARY KEY (id),
            CONSTRAINT uq_password_reset_tokens_token_digest UNIQUE (token_digest),
            CONSTRAINT ck_password_reset_tokens_reset_digest_sha256_len CHECK (length(token_digest) = 64),
            CONSTRAINT fk_password_reset_tokens_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
        )
        """
    )
    op.execute(
        "CREATE INDEX ix_password_reset_tokens_user_exp "
        "ON password_reset_tokens (user_id, expires_at)"
    )


def downgrade() -> None:
    """Drop ``password_reset_tokens`` index and table."""
    op.execute("DROP INDEX ix_password_reset_tokens_user_exp")
    op.execute("DROP TABLE password_reset_tokens")
