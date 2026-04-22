"""Import-only smoke test for the M2 Phase 1 scaffolding.

This file exists to catch import-time regressions — circular imports,
missing symbols, stray syntax errors in the newly-added modules — BEFORE
Phase 2+ integration tests exercise the full router stack. If something
here fails, no downstream handler tests have any chance of running, so
keeping the check cheap and first in the collection order means failures
surface with a minimal, unambiguous traceback.

No database, no :class:`FastAPI` app boot, no fixtures. Just imports and
type/callable checks against the symbols Phase 2+ will import by name.
"""

from __future__ import annotations

import inspect


def test_phase1_symbols_import_and_are_correctly_typed() -> None:
    """Every Phase 1 public symbol must import and be callable or a class.

    Covers:

    * :func:`daymark_api.core.auth.get_current_user` — async dependency
    * :func:`daymark_api.core.repo.user_scoped_select` — query builder
    * :class:`daymark_api.core.errors.DomainError` — error base class
    * :func:`daymark_api.core.errors.register_error_handlers` — wiring hook
    * :class:`daymark_api.schemas.common.StrictModel` — request base
    * :class:`daymark_api.schemas.common.ReadModel` — response base
    """

    from daymark_api.core.auth import get_current_user
    from daymark_api.core.errors import DomainError, register_error_handlers
    from daymark_api.core.repo import user_scoped_select
    from daymark_api.schemas.common import ReadModel, StrictModel

    # Functions / dependencies must be callable. ``get_current_user`` is an
    # async def, so ``inspect.iscoroutinefunction`` also holds — the callable
    # check alone is sufficient for the smoke gate.
    assert callable(get_current_user)
    assert inspect.iscoroutinefunction(get_current_user)
    assert callable(user_scoped_select)
    assert callable(register_error_handlers)

    # Error base and schema bases must be classes. ``DomainError`` subclasses
    # :class:`Exception`; the two schema bases subclass :class:`BaseModel`.
    assert inspect.isclass(DomainError)
    assert issubclass(DomainError, Exception)
    assert inspect.isclass(StrictModel)
    assert inspect.isclass(ReadModel)
