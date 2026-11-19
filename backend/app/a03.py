"""Standalone ASGI entry point for A03 Underpayment Detection."""
from fastapi import FastAPI

from backend.app.modules.provider_preidr.api.a03_underpayment import router

app = FastAPI(title="A03 Underpayment Detection")
app.include_router(router)
