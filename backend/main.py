from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from .config import settings
from .database import engine
from .errors import ApiError, api_error_response
from .migrations import migrate
from .models import Base
from .routes.admin import router as admin_router
from .routes.auth import router as auth_router
from .routes.events import router as events_router, admin_router as events_admin_router
from .routes.user import router as user_router


def create_app() -> FastAPI:
    app = FastAPI(title="Adal Eval: peer assessment")

    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.exception_handler(RequestValidationError)
    def validation_error(_request: Request, exc: RequestValidationError):
        # The default response echoes the submitted value back: that leaks passwords,
        # and a value such as Infinity cannot be serialised at all (HTTP 500).
        errors = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
        return JSONResponse(status_code=422, content={"detail": errors})

    app.add_exception_handler(ApiError, api_error_response)

    @app.get("/api/health")
    def health():
        return {"ok": True}

    app.include_router(auth_router)
    app.include_router(user_router)
    app.include_router(admin_router)
    app.include_router(events_router)
    app.include_router(events_admin_router)

    # Tables
    Base.metadata.create_all(bind=engine)
    migrate(engine)

    # Serve frontend as static site (API routes above take precedence)
    app.mount("/", StaticFiles(directory="frontend", html=True), name="frontend")

    return app


app = create_app()
