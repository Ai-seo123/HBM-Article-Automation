from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import Integer, String, Text, DateTime, ForeignKey
from sqlalchemy.orm import Mapped, mapped_column
from core.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class WpWorkerToken(Base):
    """Short-lived, revocable, employee-scoped authentication token for the local Playwright worker."""
    __tablename__ = "wp_worker_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    employee_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("employees.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )

    def is_valid(self) -> bool:
        if self.revoked_at is not None:
            return False
        now = _utcnow()
        exp = self.expires_at
        if exp.tzinfo is None:
            now = datetime.utcnow()
        return now < exp


class WpBrowserJob(Base):
    """
    Persistent state for a local Playwright WordPress draft-creation job.
    Idempotency key prevents duplicate drafts for the same workflow/article.
    """
    __tablename__ = "wp_browser_jobs"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    employee_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("employees.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    idempotency_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    target_url: Mapped[str] = mapped_column(String(255), nullable=False, default="https://homebusinessmag.com")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="queued", index=True)

    # JSON payload for draft creation (server-side enforced status="draft")
    draft_payload: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    # Resulting WordPress draft details
    wp_post_id: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    wp_post_status: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    draft_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    edit_url: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=_utcnow,
        onupdate=_utcnow,
    )
