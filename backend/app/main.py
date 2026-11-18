"""Shared engine application; both supported ASGI entry points expose one API."""
from backend.app.modules.provider_preidr.api import app, health_check

__all__ = ["app", "health_check"]
