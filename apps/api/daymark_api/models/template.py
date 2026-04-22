"""ORM model for the ``templates`` table.

A **template** is a page layout: items, paper size, language, and rendering
config packed into a JSONB blob so the layout can evolve without schema
migrations. Templates belong to a user (``user_id``) and deletion is
RESTRICTED — losing a user would orphan every page ever printed from their
templates, so we force the caller to handle the consequences explicitly.

``is_active=False`` is the soft-delete marker: past ``page_instances``
already embed ``template_version`` so historical rendering stays reproducible
even after the template is deactivated.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy import Boolean, ForeignKey, Integer, String
from sqlalchemy.dialects.postgresql import JSONB, UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from daymark_api.core.base import Base, TimestampMixin, UUIDPrimaryKey

if TYPE_CHECKING:
    import uuid

    from daymark_api.models.page_instance import PageInstance
    from daymark_api.models.template_item import TemplateItem
    from daymark_api.models.user import User


class Template(Base, UUIDPrimaryKey, TimestampMixin):
    """Reusable page layout definition.

    Attributes:
        user_id: FK to :class:`User`. ``ON DELETE RESTRICT`` — deleting a
            user with templates must fail at the DB level.
        name: Internal identifier for the template (shown in dashboards,
            not printed on pages).
        title: Large text rendered at the top of every printed page.
        subtitle: Optional second line under the title.
        paper_size: A4 / Letter / etc. Free-form string; the PDF renderer
            is the authority on what it accepts. Defaults to A4 because
            that's what the v1 single user prints on.
        language: ISO locale for date strings, item labels, and UI
            fallbacks. Defaults to ``es`` (Rioplatense Spanish), matching
            the v1 user.
        version: Bumped whenever a breaking layout change ships. Every
            ``page_instances`` row snapshots this value in
            ``template_version`` so old pages stay reproducible.
        layout_config: JSONB blob with renderer-specific config (margins,
            font sizes, ROI offsets). Defaults to an empty object so the
            renderer can rely on always getting a dict, never NULL.
        is_active: Soft-delete flag. Inactive templates stay in the DB
            (history integrity) but are filtered out of create/list UIs.
    """

    __tablename__ = "templates"

    user_id: Mapped["uuid.UUID"] = mapped_column(
        PgUUID(as_uuid=True),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(255), nullable=True)
    paper_size: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default="A4",
        server_default="A4",
    )
    language: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="es",
        server_default="es",
    )
    version: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=1,
        server_default="1",
    )
    layout_config: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
        default=dict,
        server_default="{}",
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean,
        nullable=False,
        default=True,
        server_default="true",
    )

    user: Mapped["User"] = relationship("User", back_populates="templates")
    # ORM-level cascade mirrors the FK ON DELETE CASCADE on template_items.
    # With `delete-orphan` a template_item removed from this list is deleted
    # on flush — the FK alone can't enforce that because the child row still
    # has a valid parent ID until the session commits.
    items: Mapped[list["TemplateItem"]] = relationship(
        "TemplateItem",
        back_populates="template",
        cascade="all, delete-orphan",
    )
    page_instances: Mapped[list["PageInstance"]] = relationship(
        "PageInstance",
        back_populates="template",
    )


__all__ = ["Template"]
