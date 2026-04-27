"""Domain service modules for the Daymark API.

A **service** here means "pure business logic that operates on
already-fetched ORM rows or in-memory data structures". Services
do NOT open DB connections themselves — they consume what the
router already eager-loaded — and they do NOT return Pydantic
schemas — those are the router's job (services return typed
dataclasses or plain primitives, the router serializes).

This split lets the router stay thin (parse → eager-load → call
service → serialize) and keeps services unit-testable without a
DB or HTTP fixture: every helper takes plain Python inputs and
returns plain Python outputs.

Adding a service module: drop a new file here (e.g. ``analytics.py``,
``streaks.py``), keep the imports inward (``daymark_api.models``,
``daymark_api.schemas`` for type aliases only) and out (no router
imports) so the dependency arrows stay one-way.
"""
