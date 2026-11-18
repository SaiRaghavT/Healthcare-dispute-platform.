"""Standalone ASGI entry point for A02 Claim Analysis."""
from fastapi import FastAPI

from backend.app.modules.provider_preidr.api.a02_claim_analysis import router

app = FastAPI(title="A02 Claim Analysis")
app.include_router(router)
