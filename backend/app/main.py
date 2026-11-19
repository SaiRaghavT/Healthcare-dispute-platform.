"""Shared ASGI entry point for the Provider Pre-IDR application."""

from backend.app.modules.provider_preidr.api import app, health_check

__all__ = ["app", "health_check"]
