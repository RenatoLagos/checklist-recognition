"""ORM model registry for the Daymark schema.

**Importing this package is the contract** that makes every ORM class
attach itself to :data:`Base.metadata`. Anything that needs the full
schema — the FastAPI lifespan, the Alembic ``env.py`` setting
``target_metadata``, the integration-test fixture that runs
``alembic upgrade head`` against a disposable DB — imports this module
(or ``from daymark_api.models import *``) so every table is registered.

Adding a new model? Create the file, then add it here. Forgetting this
step is silent: Alembic autogenerate will simply fail to see the new
table and migrations will drift. The tradeoff (one extra import) is
cheap for the guarantee (Alembic sees everything we ship).
"""

from __future__ import annotations

from daymark_api.models.audit_log import AuditLog
from daymark_api.models.challenge import Challenge
from daymark_api.models.item_result import ItemResult
from daymark_api.models.page_instance import PageInstance
from daymark_api.models.scan import Scan
from daymark_api.models.template import Template
from daymark_api.models.template_item import TemplateItem
from daymark_api.models.user import User

__all__ = [
    "AuditLog",
    "Challenge",
    "ItemResult",
    "PageInstance",
    "Scan",
    "Template",
    "TemplateItem",
    "User",
]
