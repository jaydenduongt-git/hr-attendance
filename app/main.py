"""FastAPI read-only Vietnamese-first HR Portal (Week 3 local-first)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.engine import Engine

from app.auth import PortalUser, require_roles
from app.config import get_settings
from app.db import (
    fetch_adjustments,
    fetch_cockpit,
    fetch_daily_attendance,
    fetch_directory,
    fetch_heartbeats,
    fetch_periods,
    fetch_risk_queue,
    get_engine,
)

APP_DIR = Path(__file__).resolve().parent
TEMPLATES = Jinja2Templates(directory=str(APP_DIR / "templates"))
TEMPLATES.env.autoescape = True

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "object-src 'none'; "
    "base-uri 'self'; "
    "frame-ancestors 'none'"
)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    get_settings().validate_startup_security()
    yield


def create_app() -> FastAPI:
    application = FastAPI(
        title="PMK Foods HR Portal",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        lifespan=lifespan,
    )

    @application.middleware("http")
    async def security_headers(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP_POLICY
        response.headers["Cache-Control"] = "no-store, max-age=0"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    application.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    @application.get("/healthz", response_class=JSONResponse)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/", response_class=HTMLResponse)
    def founder_cockpit(
        request: Request,
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        context: dict[str, Any] = {
            "request": request,
            "user": user,
            "active_nav": "cockpit",
            "page_title": "Bảng điều khiển",
            "cockpit": fetch_cockpit(engine),
            "periods": fetch_periods(engine),
            "heartbeats": fetch_heartbeats(engine, limit=5),
        }
        return TEMPLATES.TemplateResponse(request=request, name="cockpit.html", context=context)

    @application.get("/workhours", response_class=HTMLResponse)
    def workhours(
        request: Request,
        branch: str = Query(default="", max_length=20),
        q: str = Query(default="", max_length=50),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        rows = fetch_daily_attendance(engine, branch_code=branch, search=q)
        context: dict[str, Any] = {
            "request": request,
            "user": user,
            "active_nav": "workhours",
            "page_title": "Giờ công hàng ngày",
            "rows": rows,
            "branch": branch,
            "q": q,
        }
        return TEMPLATES.TemplateResponse(request=request, name="workhours.html", context=context)

    @application.get("/partials/workhours", response_class=HTMLResponse)
    def workhours_partial(
        request: Request,
        branch: str = Query(default="", max_length=20),
        q: str = Query(default="", max_length=50),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        rows = fetch_daily_attendance(engine, branch_code=branch, search=q)
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/workhours_rows.html",
            context={"request": request, "user": user, "rows": rows},
        )

    @application.get("/rule-trace", response_class=HTMLResponse)
    def rule_trace(
        request: Request,
        q: str = Query(default="", max_length=50),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        rows = fetch_daily_attendance(engine, search=q, limit=50)
        return TEMPLATES.TemplateResponse(
            request=request,
            name="rule_trace.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "rule_trace",
                "page_title": "Giải trình quy tắc",
                "rows": rows,
                "q": q,
            },
        )

    @application.get("/risk", response_class=HTMLResponse)
    def risk_queue(
        request: Request,
        branch: str = Query(default="", max_length=20),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        rows = fetch_risk_queue(engine, branch_code=branch)
        return TEMPLATES.TemplateResponse(
            request=request,
            name="risk.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "risk",
                "page_title": "Cảnh báo bất thường",
                "rows": rows,
                "branch": branch,
            },
        )

    @application.get("/partials/risk", response_class=HTMLResponse)
    def risk_partial(
        request: Request,
        branch: str = Query(default="", max_length=20),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        rows = fetch_risk_queue(engine, branch_code=branch)
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/risk_rows.html",
            context={"request": request, "user": user, "rows": rows},
        )

    @application.get("/adjustments", response_class=HTMLResponse)
    def adjustments(
        request: Request,
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        rows = fetch_adjustments(engine)
        return TEMPLATES.TemplateResponse(
            request=request,
            name="adjustments.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "adjustments",
                "page_title": "Yêu cầu điều chỉnh",
                "rows": rows,
            },
        )

    @application.get("/directory", response_class=HTMLResponse)
    def directory(
        request: Request,
        q: str = Query(default="", max_length=50),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        rows = fetch_directory(engine, search=q)
        return TEMPLATES.TemplateResponse(
            request=request,
            name="directory.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "directory",
                "page_title": "Danh bạ nhân sự",
                "rows": rows,
                "q": q,
            },
        )

    return application


app = create_app()
