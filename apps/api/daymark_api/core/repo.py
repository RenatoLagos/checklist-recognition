"""Cross-cutting query helpers for the Daymark API.

This module centralizes the **user-scoping guardrail**: every list / get
query the API performs MUST pass through either :func:`user_scoped_select`
(for models that carry a direct ``user_id`` FK) or :func:`page_scoped_select`
(for models reachable from the authenticated user only transitively through
a parent :class:`~daymark_api.models.challenge.Challenge`), so the resulting
SQL always carries ``WHERE challenges.user_id = :user_id``. Scattering
``filter(Model.user_id == user.id)`` across every router is the classic
way authorization bugs leak through — one forgotten filter and a caller
sees another user's rows. Funneling every query through one helper means
the scoping is done in exactly one place and cannot be accidentally
skipped.

Contract:

* **Never** accept a client-provided ``user_id``. The caller passes the
  :class:`User` resolved by :func:`daymark_api.core.auth.get_current_user`
  and the helper derives ``user_id`` from that instance — so the
  application layer is the single source of truth for "whose rows am I
  looking at".
* **Fail fast** on models the helper does not recognize. Passing an
  unsupported model is a programming bug, not a data condition, so we
  raise :class:`TypeError` at call time instead of silently returning a
  fully-unscoped query.

Two helpers, two intents
------------------------

* :func:`user_scoped_select` — for models with a direct ``user_id``
  column (e.g. :class:`~daymark_api.models.template.Template`,
  :class:`~daymark_api.models.challenge.Challenge`). SQL:
  ``SELECT * FROM <model> WHERE user_id = :user_id``.

* :func:`page_scoped_select` — for models reachable only transitively
  through a :class:`~daymark_api.models.challenge.Challenge` (namely
  :class:`~daymark_api.models.page_instance.PageInstance` and
  :class:`~daymark_api.models.item_result.ItemResult`). SQL JOINs to
  ``challenges`` and filters by ``challenges.user_id`` (ADR-020).

ADR-020 rationale: a dedicated second function (instead of a flag on
:func:`user_scoped_select`) preserves the fail-fast guardrail — a
``user_scoped_select(PageInstance, user)`` call still raises
:class:`TypeError` and flags the mistake at code-review time, instead of
silently bypassing direct scoping via an "override" flag.
"""

from __future__ import annotations

from typing import TypeVar

from sqlalchemy import Select, select
from sqlalchemy.inspection import inspect

from daymark_api.models.challenge import Challenge
from daymark_api.models.item_result import ItemResult
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.user import User

_T = TypeVar("_T")


def user_scoped_select(model: type[_T], user: User) -> Select[tuple[_T]]:
    """Return a ``SELECT`` for ``model`` already scoped to ``user``.

    Produces the SQLAlchemy equivalent of::

        SELECT * FROM <model.__tablename__> WHERE user_id = :user_id

    with the bound parameter populated from ``user.id``. Callers compose
    further clauses (``.where(...)``, ``.order_by(...)``, ``.limit(...)``)
    on the returned :class:`~sqlalchemy.Select` exactly as they would on
    a raw ``select(model)``.

    **Never trust client-provided ``user_id``**; always derive it from
    :func:`daymark_api.core.auth.get_current_user` and pass the resolved
    :class:`User` to this helper. That way the request body cannot forge
    rows into another user's scope.

    Parameters:
        model: A SQLAlchemy mapped class (e.g. :class:`Template`,
            :class:`Challenge`). Must declare a ``user_id`` column on
            its mapper.
        user: The authenticated :class:`User` returned by
            :func:`daymark_api.core.auth.get_current_user`.

    Returns:
        A :class:`~sqlalchemy.Select` for ``model`` with a ``WHERE
        user_id = :user_id`` clause already attached.

    Raises:
        TypeError: When ``model`` has no ``user_id`` column. This is a
            programming error — the caller picked a model the guardrail
            cannot protect (e.g. :class:`User` itself, or a table whose
            scoping is transitive through a parent — use
            :func:`page_scoped_select` instead).
    """

    mapper = inspect(model)
    if mapper is None or "user_id" not in mapper.columns:
        raise TypeError(f"Model {model.__name__} has no user_id column")
    return select(model).where(model.user_id == user.id)  # type: ignore[attr-defined]


def page_scoped_select(model: type[_T], user: User) -> Select[tuple[_T]]:
    """Return a ``SELECT`` for ``model`` scoped through ``challenges.user_id``.

    For models reachable from the authenticated user ONLY transitively
    through a :class:`~daymark_api.models.challenge.Challenge`:
    :class:`~daymark_api.models.page_instance.PageInstance` and
    :class:`~daymark_api.models.item_result.ItemResult`. Direct-owned
    models (Template, Challenge) MUST use :func:`user_scoped_select`
    instead.

    Emitted SQL for :class:`PageInstance`::

        SELECT page_instances.* FROM page_instances
        JOIN challenges ON challenges.id = page_instances.challenge_id
        WHERE challenges.user_id = :user_id

    Emitted SQL for :class:`ItemResult`::

        SELECT item_results.* FROM item_results
        JOIN page_instances ON page_instances.id = item_results.page_instance_id
        JOIN challenges ON challenges.id = page_instances.challenge_id
        WHERE challenges.user_id = :user_id

    Explicit ``if model is X`` branches (not a registry dict) because
    each model needs a different JOIN shape. A registry would obscure
    the SQL for :class:`ItemResult`'s two-hop join. Adding a new
    transitively-owned model is a one-branch addition here instead of
    widening :func:`user_scoped_select`'s contract.

    Parameters:
        model: Either :class:`PageInstance` or :class:`ItemResult`.
        user: The authenticated :class:`User` returned by
            :func:`daymark_api.core.auth.get_current_user`.

    Returns:
        A :class:`~sqlalchemy.Select` already joined to ``challenges``
        and filtered by ``challenges.user_id = :user_id``. Callers may
        chain ``.where(...)`` / ``.order_by(...)`` freely.

    Raises:
        TypeError: When ``model`` is not a supported transitively-owned
            model. This is a programming error: direct-owned models
            (Template, Challenge) must use :func:`user_scoped_select`
            and a bare ``select(model)`` is NEVER a legitimate path.
    """

    if model is PageInstance:
        return (  # type: ignore[return-value]
            select(PageInstance)
            .join(Challenge, Challenge.id == PageInstance.challenge_id)
            .where(Challenge.user_id == user.id)
        )
    if model is ItemResult:
        return (  # type: ignore[return-value]
            select(ItemResult)
            .join(PageInstance, PageInstance.id == ItemResult.page_instance_id)
            .join(Challenge, Challenge.id == PageInstance.challenge_id)
            .where(Challenge.user_id == user.id)
        )
    raise TypeError(
        f"Model {model.__name__} not supported by page_scoped_select. "
        "Direct-owned models must use user_scoped_select.",
    )


__all__ = ["page_scoped_select", "user_scoped_select"]
