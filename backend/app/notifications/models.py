"""State for the owner inbox. App names survive deletion, subscriptions do not."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import JSON, DateTime, ForeignKey, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.auth.models import Base

DATA = JSON().with_variant(JSONB(), "postgresql")
TIME = DateTime(timezone=True)
CATEGORIES = {
    "availability": "Доступность",
    "resources": "Нагрузка",
    "quotas": "Квоты",
    "administration": "Действия администратора",
    "images": "Публикация образов",
    "updates": "Обновления приложений",
    "tls": "TLS-сертификаты",
}
APP_CATEGORIES = ("availability", "resources", "updates", "tls")


class Service(Base):
    __tablename__ = "notification_service"
    id: Mapped[int] = mapped_column(primary_key=True)
    installed_at: Mapped[datetime] = mapped_column(TIME, server_default=func.now())
    enabled: Mapped[bool] = mapped_column(default=False)
    changed_at: Mapped[datetime] = mapped_column(TIME, server_default=func.now())
    heartbeat: Mapped[datetime | None] = mapped_column(TIME)
    configured: Mapped[bool] = mapped_column(default=False)
    endpoint: Mapped[str | None] = mapped_column(Text)
    last_error: Mapped[str | None] = mapped_column(Text)


class Contact(Base):
    __tablename__ = "notification_contacts"
    user_id: Mapped[UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    address: Mapped[str | None] = mapped_column(Text)
    directory: Mapped[bool] = mapped_column(default=False)
    pending: Mapped[str | None] = mapped_column(Text)
    challenge: Mapped[UUID | None]
    issued_at: Mapped[datetime | None] = mapped_column(TIME)
    attempts: Mapped[int] = mapped_column(default=0)
    version: Mapped[int] = mapped_column(default=0)
    preferences: Mapped[dict] = mapped_column(DATA, default=dict)


class Overrides(Base):
    __tablename__ = "notification_overrides"
    app_id: Mapped[UUID] = mapped_column(
        ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    preferences: Mapped[dict] = mapped_column(DATA, default=dict)


class Notice(Base):
    __tablename__ = "notifications"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    subject: Mapped[UUID]
    app_id: Mapped[UUID | None]
    app_name: Mapped[str | None]
    category: Mapped[str]
    code: Mapped[str]
    severity: Mapped[str]
    title: Mapped[str]
    message: Mapped[str]
    active: Mapped[bool]
    alerted: Mapped[bool] = mapped_column(default=False)
    history: Mapped[list] = mapped_column(DATA, default=list)
    version: Mapped[int] = mapped_column(default=0)
    read_version: Mapped[int] = mapped_column(default=0)
    created_at: Mapped[datetime] = mapped_column(TIME, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TIME, server_default=func.now())


class FolderStop(Base):
    __tablename__ = "notification_folder_stops"
    app_id: Mapped[UUID] = mapped_column(
        ForeignKey("apps.id", ondelete="CASCADE"), primary_key=True
    )
    notice_id: Mapped[UUID] = mapped_column(ForeignKey("notifications.id", ondelete="CASCADE"))


class Delivery(Base):
    __tablename__ = "notification_delivery"
    __table_args__ = (UniqueConstraint("notice_id", "kind"),)
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    notice_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("notifications.id", ondelete="CASCADE")
    )
    kind: Mapped[str]
    state: Mapped[str] = mapped_column(default="queued")
    attempts: Mapped[int] = mapped_column(default=0)
    address_version: Mapped[int] = mapped_column(default=0)
    challenge: Mapped[UUID | None]
    retry_used: Mapped[bool] = mapped_column(default=False)
    next_at: Mapped[datetime] = mapped_column(TIME, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TIME, server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(TIME, server_default=func.now())
    error: Mapped[str | None] = mapped_column(Text)
