"""Точка входа web-процесса: uvicorn app.main:app"""

from __future__ import annotations

import logging
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.api.v1 import router
from app.config import get_settings

logger = logging.getLogger("sportiq")

_CODES = {400: "validation", 401: "unauthorized", 403: "forbidden", 404: "not_found", 405: "validation", 422: "validation", 429: "rate_limited"}


def create_app() -> FastAPI:
    settings = get_settings()
    settings.validate_for_runtime()

    app = FastAPI(
        title="SPORTIQ API",
        version="0.1.0",
        docs_url="/api/docs" if settings.env == "dev" else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.env == "dev" else None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT"],
        allow_headers=["Authorization", "Content-Type"],
        expose_headers=["Retry-After", "X-Request-ID"],
    )

    @app.middleware("http")
    async def request_id(request: Request, call_next):  # noqa: ANN001, ANN202
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:16]
        response = await call_next(request)
        response.headers["X-Request-ID"] = rid
        return response

    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        detail = exc.detail if isinstance(exc.detail, dict) else {
            "code": _CODES.get(exc.status_code, "server_error"),
            "message": str(exc.detail),
        }
        return JSONResponse(detail, status_code=exc.status_code, headers=getattr(exc, "headers", None))

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        fields = [".".join(str(p) for p in e.get("loc", [])[1:]) for e in exc.errors()]
        return JSONResponse(
            {"code": "validation", "message": "Некорректный запрос", "fields": fields},
            status_code=422,
        )

    @app.exception_handler(Exception)
    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Трассировка — только в лог сервера, клиенту — общее сообщение.
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"code": "server_error", "message": "Внутренняя ошибка сервера"}, status_code=500)

    app.include_router(router)
    # Эмблемы клубов (скачаны один раз, хранятся локально); без авторизации — это картинки, не данные
    from pathlib import Path

    from fastapi.staticfiles import StaticFiles

    media = Path(settings.media_dir)
    media.mkdir(parents=True, exist_ok=True)
    app.mount("/media", StaticFiles(directory=media), name="media")
    # Mini App (собранный фронтенд) — с корня; монтируется последним, чтобы не перекрывать /api и /media
    if settings.frontend_dir and (Path(settings.frontend_dir) / "index.html").is_file():
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")

        @app.middleware("http")
        async def no_cache_index(request: Request, call_next):  # noqa: ANN001, ANN202
            # страница — всегда свежая (сборки с хешем в имени кешируются как обычно)
            response = await call_next(request)
            path = request.url.path
            if path == "/" or path.endswith(".html") or path.endswith("api.json"):
                response.headers["Cache-Control"] = "no-cache"
            return response
    return app


app = create_app()
