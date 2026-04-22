"""Pydantic request/response schemas for the Daymark API.

Each router lives in its own submodule (``templates.py``, ``challenges.py``,
etc.). Shared enums, literal types, and base classes live in
:mod:`daymark_api.schemas.common` so every schema module imports the same
primitives and the wire contract stays consistent across domains.
"""
