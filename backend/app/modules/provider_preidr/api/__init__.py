"""Provider Pre-IDR API package.

Load the full application only when requested. Importing an individual router
does not initialize unrelated agents or their infrastructure.
"""
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .application import app, health_check


def __getattr__(name: str):
    if name in {"app", "health_check"}:
        from . import application

        return getattr(application, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
