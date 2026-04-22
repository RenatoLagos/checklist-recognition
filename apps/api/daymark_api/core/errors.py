"""Domain error hierarchy and shared FastAPI exception handlers.

Every write-path endpoint in the Daymark API translates a handful of
low-level failure modes into a **uniform** JSON error shape so the
frontend and third-party clients see the same ``{"detail": "..."}``
body regardless of which layer raised. The spec for
``api/errors`` pins the shape at ``{"detail": str}`` with a ``status_code``
drawn from the domain.

Two sources of errors exist in the stack:

1. **Domain errors raised by handlers** — subclasses of :class:`DomainError`
   with a ``status_code`` and ``detail``. The handler layer raises these
   directly (e.g. ``raise NotFoundError("Template not found")``) and the
   registered handler serializes them.

2. **SQLAlchemy errors that escape into the request cycle** — a unique
   constraint violation (:class:`~sqlalchemy.exc.IntegrityError`) or a
   missing row (:class:`~sqlalchemy.exc.NoResultFound`) that the handler
   code did not pre-empt. We catch these at the app layer and collapse
   them to the same ``{"detail": "..."}`` shape with a sensible status
   code so callers never see a 500 for what is really a 404 or 409.

All three handlers are wired by :func:`register_error_handlers`, which
the app factory invokes right after ``FastAPI(...)`` is constructed.
Adding a new domain error means subclassing :class:`DomainError` with
the right ``status_code`` — no handler changes required because they
all flow through the same base-class handler.
"""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, NoResultFound

logger = logging.getLogger(__name__)


class DomainError(Exception):
    """Base class for application-layer errors with an HTTP status code.

    Subclasses pin ``status_code`` to a specific HTTP code (404, 409,
    etc.) and callers raise them from handlers; the registered
    :func:`domain_error_handler` serializes any subclass uniformly.

    Attributes:
        status_code: HTTP status code returned to the client. Subclasses
            override this at the class level so callers can raise them
            without ever thinking about the wire shape.
        detail: Human-readable message placed under the ``detail`` key
            of the JSON body. Defaults to the subclass' class-level
            ``detail`` when callers omit it, so ``raise NotFoundError()``
            produces a sensible message with no arguments.
    """

    status_code: int = status.HTTP_500_INTERNAL_SERVER_ERROR
    detail: str = "Internal server error"

    def __init__(self, detail: str | None = None) -> None:
        """Initialize the error, optionally overriding the class-level detail.

        Parameters:
            detail: Custom per-instance message. When omitted, the
                subclass' class-level :attr:`detail` is used so a bare
                ``raise NotFoundError()`` still produces a useful body.
        """

        if detail is not None:
            self.detail = detail
        super().__init__(self.detail)


class NotFoundError(DomainError):
    """Resource identified by the request does not exist (HTTP 404)."""

    status_code: int = status.HTTP_404_NOT_FOUND
    detail: str = "Not Found"


class ConflictError(DomainError):
    """Request violates a domain invariant or unique constraint (HTTP 409)."""

    status_code: int = status.HTTP_409_CONFLICT
    detail: str = "Conflict"


async def domain_error_handler(
    request: Request,
    exc: DomainError,
) -> JSONResponse:
    """Serialize any :class:`DomainError` subclass to ``{"detail": str}``.

    Uses the exception's ``status_code`` and ``detail`` verbatim so each
    subclass keeps control of its own wire contract. Nothing is logged
    here — domain errors are expected flow (a client asked for a missing
    template), not incidents worth paging on.

    Parameters:
        request: The incoming FastAPI :class:`~starlette.requests.Request`.
            Unused, present only because FastAPI's handler signature
            requires it.
        exc: The :class:`DomainError` raised by a handler.

    Returns:
        A :class:`~fastapi.responses.JSONResponse` with the exception's
        ``status_code`` and a body of ``{"detail": exc.detail}``.
    """

    del request  # unused, required by FastAPI handler signature
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )


async def integrity_error_handler(
    request: Request,
    exc: IntegrityError,
) -> JSONResponse:
    """Collapse any unhandled :class:`IntegrityError` into a 409 response.

    A handler that forgets to pre-check a uniqueness invariant would
    otherwise bubble a SQLAlchemy traceback out as a 500. We treat this
    as a 409 Conflict with a generic body — the frontend sees a
    predictable error shape and the original exception is logged with
    traceback so the operator can still debug the underlying cause.

    Parameters:
        request: The incoming FastAPI :class:`~starlette.requests.Request`
            (unused, required by signature).
        exc: The raw :class:`~sqlalchemy.exc.IntegrityError` that
            escaped the handler.

    Returns:
        A 409 :class:`~fastapi.responses.JSONResponse` with a generic
        ``{"detail": "Database constraint violated"}`` body.
    """

    del request  # unused, required by FastAPI handler signature
    logger.exception("Unhandled IntegrityError bubbled from handler", exc_info=exc)
    return JSONResponse(
        status_code=status.HTTP_409_CONFLICT,
        content={"detail": "Database constraint violated"},
    )


async def no_result_found_handler(
    request: Request,
    exc: NoResultFound,
) -> JSONResponse:
    """Collapse :class:`NoResultFound` into a 404 response.

    Handlers that call ``.one()`` or ``.scalar_one()`` rely on this
    shortcut: if the row is missing, SQLAlchemy raises
    :class:`~sqlalchemy.exc.NoResultFound` and this handler turns it
    into a 404 with the same wire shape as an explicit
    :class:`NotFoundError`. Saves every handler from writing the same
    try/except boilerplate.

    Parameters:
        request: The incoming FastAPI :class:`~starlette.requests.Request`
            (unused, required by signature).
        exc: The :class:`~sqlalchemy.exc.NoResultFound` raised by the
            ORM when a required row was absent.

    Returns:
        A 404 :class:`~fastapi.responses.JSONResponse` with body
        ``{"detail": "Not Found"}``.
    """

    del request, exc  # unused, required by FastAPI handler signature
    return JSONResponse(
        status_code=status.HTTP_404_NOT_FOUND,
        content={"detail": "Not Found"},
    )


def register_error_handlers(app: FastAPI) -> None:
    """Wire every shared exception handler onto ``app``.

    Called exactly once from the app factory in :mod:`daymark_api.main`
    immediately after ``app = FastAPI(...)``. Adding a new
    cross-cutting handler means registering it here so the main module
    stays a thin orchestration file.

    Parameters:
        app: The :class:`FastAPI` instance built in
            :mod:`daymark_api.main`.
    """

    app.add_exception_handler(DomainError, domain_error_handler)
    app.add_exception_handler(IntegrityError, integrity_error_handler)
    app.add_exception_handler(NoResultFound, no_result_found_handler)


__all__ = [
    "ConflictError",
    "DomainError",
    "NotFoundError",
    "domain_error_handler",
    "integrity_error_handler",
    "no_result_found_handler",
    "register_error_handlers",
]
