"""Standalone ASGI entry point for A01 provider claim intake."""
from fastapi import FastAPI

from backend.app.modules.provider_preidr.api.canonical_claims import router

app = FastAPI(title="A01 Claim Intake")
app.include_router(router)
