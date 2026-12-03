from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import router
from .config import settings
from .py07_api import py07_app
from .py08_api import py08_app
from .py11_api import py11_app
from .py12_api import py12_app
from .py13_api import py13_app
from .py15_api import py15_app
from .py16_api import py16_app

app = FastAPI(title=settings.app_name, version="0.1.0", description="Payer-side Pre-IDR workflow and decision support.")
app.add_middleware(CORSMiddleware, allow_origins=settings.allowed_origins, allow_credentials=True,
                   allow_origin_regex=(r"^https?://(?:localhost|127\.0\.0\.1)(?::\d+)?$"
                                       if settings.environment == "development" else None),
                   allow_methods=["*"], allow_headers=["*"])
app.include_router(router)
app.mount("/api/v1/py07", py07_app)
app.mount("/api/v1/py08", py08_app)
app.mount("/api/v1/py11", py11_app)
app.mount("/api/v1/py12", py12_app)
app.mount("/api/v1/py13", py13_app)
app.mount("/api/v1/py15", py15_app)
app.mount("/api/v1/py16", py16_app)


@app.get("/")
def root():
    return {"name": settings.app_name, "docs": "/docs"}
