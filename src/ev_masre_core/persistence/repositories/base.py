"""Shared repository pagination primitives and persistence exceptions."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.exc import IntegrityError

from ev_masre_core.shared.errors import ConflictError, NotFoundError

DEFAULT_PAGE_LIMIT = 50
MAX_PAGE_LIMIT = 200


@dataclass(frozen=True, slots=True)
class PaginationParams:
    """Bounded offset/limit pagination parameters."""

    limit: int = DEFAULT_PAGE_LIMIT
    offset: int = 0

    def __post_init__(self) -> None:
        """Validate pagination bounds."""
        if self.limit < 1 or self.limit > MAX_PAGE_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_PAGE_LIMIT}.")
        if self.offset < 0:
            raise ValueError("offset must be non-negative.")


@dataclass(frozen=True, slots=True)
class Page[ModelT]:
    """Bounded paginated query result."""

    items: list[ModelT]
    limit: int
    offset: int
    has_more: bool


def translate_integrity_error(exc: IntegrityError, *, entity: str) -> ConflictError:
    """Translate a SQLAlchemy IntegrityError into a safe domain ConflictError."""
    return ConflictError(
        f"Constraint violation while persisting {entity}.",
        code="integrity_conflict",
        details={"entity": entity},
    )


def not_found(entity: str) -> NotFoundError:
    """Return a normalized NotFoundError without leaking tenant existence."""
    return NotFoundError(f"{entity} not found.", details={"entity": entity})
