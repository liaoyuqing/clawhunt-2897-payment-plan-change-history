from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from .errors import AppError
from .routers import router

logger = logging.getLogger("crm.payment")


def create_app() -> FastAPI:
    app = FastAPI(
        title="CRM Payment Plan Change History",
        version="1.0.0",
        description=("Field registration, write points and history endpoints that put "
                     "contract installments onto the shared change history."),
    )
    app.include_router(router)

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": {"code": exc.code, "message": exc.message}},
        )

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    return app


app = create_app()
