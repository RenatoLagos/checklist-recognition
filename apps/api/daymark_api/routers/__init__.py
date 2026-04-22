"""FastAPI routers for the Daymark API.

Each submodule exposes a single :class:`~fastapi.APIRouter` instance
named ``router`` with its own URL prefix and tag. The
:mod:`daymark_api.main` module imports each and mounts them under the
shared ``/api/v1`` prefix via
:meth:`APIRouter.include_router`, so adding a new domain is a two-line
change in :mod:`daymark_api.main` plus a new submodule here — no shared
state, no god-router to edit.
"""
