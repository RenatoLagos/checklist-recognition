"""Cross-cutting query helpers for the Daymark API.

This module centralizes the **user-scoping guardrail**: every list / get
query the API performs MUST pass through :func:`user_scoped_select` so
the resulting SQL always carries ``WHERE user_id = :user_id``. Scattering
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
* **Fail fast** on models without a ``user_id`` column. v1's schema has
  a ``user_id`` FK on every table users can reach directly
  (``templates``, ``challenges``, and — transitively — ``template_items``
  via their parent). Passing a model that does not carry one is a
  programming bug, not a data condition, so we raise :class:`TypeError`
  at call time instead of silently returning a fully-unscoped query.
"""

from __future__ import annotations

from typing import TypeVar

from sqlalchemy import Select, select
from sqlalchemy.inspection import inspect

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
            scoping is transitive through a parent).
    """

    mapper = inspect(model)
    if mapper is None or "user_id" not in mapper.columns:
        raise TypeError(f"Model {model.__name__} has no user_id column")
    return select(model).where(model.user_id == user.id)  # type: ignore[attr-defined]


__all__ = ["user_scoped_select"]
