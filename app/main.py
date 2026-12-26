"""FastAPI read-only Vietnamese-first HR Portal (Week 3 local-first)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from fastapi import Depends, FastAPI, Query, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.engine import Engine

from app.auth import PortalUser, require_roles
from app.config import get_settings
from app.db import (
    DEFAULT_PAGE_SIZE,
    fetch_adjustments,
    fetch_branch_summary,
    fetch_cockpit,
    fetch_daily_attendance_page,
    fetch_directory_page,
    fetch_employee_summary_page,
    fetch_fraud_30d,
    fetch_fraud_signals_page,
    fetch_fraud_tier_counts,
    fetch_heartbeats,
    fetch_periods,
    fetch_risk_flag_counts,
    fetch_risk_queue_page,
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


def _query_url(base_path: str, **params: Any) -> str:
    clean = {k: v for k, v in params.items() if v not in ("", None, False)}
    return f"{base_path}?{urlencode(clean)}" if clean else base_path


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
            "branches": fetch_branch_summary(engine),
            "periods": fetch_periods(engine),
            "heartbeats": fetch_heartbeats(engine, limit=5),
            "risk_flags": fetch_risk_flag_counts(engine, include_demo=False),
            "fraud_tiers": fetch_fraud_tier_counts(engine),
        }
        return TEMPLATES.TemplateResponse(request=request, name="cockpit.html", context=context)

    @application.get("/workhours", response_class=HTMLResponse)
    def workhours(
        request: Request,
        branch: str = Query(default="", max_length=20),
        q: str = Query(default="", max_length=50),
        date: str = Query(default="", max_length=10),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_daily_attendance_page(
            engine,
            branch_code=branch,
            search=q,
            attendance_date=date,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {"branch": branch, "q": q, "date": date, "include_demo": include_demo or None}
        context: dict[str, Any] = {
            "request": request,
            "user": user,
            "active_nav": "workhours",
            "page_title": "Giờ công hàng ngày",
            "pager": pager,
            "branch": branch,
            "q": q,
            "date": date,
            "include_demo": include_demo,
            "prev_url": _query_url("/workhours", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
            "next_url": _query_url("/workhours", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            "prev_hx_url": _query_url("/partials/workhours", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
            "next_hx_url": _query_url("/partials/workhours", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
        }
        return TEMPLATES.TemplateResponse(request=request, name="workhours.html", context=context)

    @application.get("/partials/workhours", response_class=HTMLResponse)
    def workhours_partial(
        request: Request,
        branch: str = Query(default="", max_length=20),
        q: str = Query(default="", max_length=50),
        date: str = Query(default="", max_length=10),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_daily_attendance_page(
            engine,
            branch_code=branch,
            search=q,
            attendance_date=date,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {"branch": branch, "q": q, "date": date, "include_demo": include_demo or None}
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/workhours_panel.html",
            context={
                "request": request,
                "user": user,
                "pager": pager,
                "prev_url": _query_url("/workhours", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/workhours", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
                "prev_hx_url": _query_url("/partials/workhours", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_hx_url": _query_url("/partials/workhours", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/rule-trace", response_class=HTMLResponse)
    def rule_trace(
        request: Request,
        q: str = Query(default="", max_length=50),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_daily_attendance_page(
            engine,
            search=q,
            include_demo=include_demo,
            page=page,
            page_size=50,
        )
        filters = {"q": q, "include_demo": include_demo or None}
        return TEMPLATES.TemplateResponse(
            request=request,
            name="rule_trace.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "rule_trace",
                "page_title": "Giải trình quy tắc",
                "pager": pager,
                "q": q,
                "include_demo": include_demo,
                "prev_url": _query_url("/rule-trace", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/rule-trace", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/risk", response_class=HTMLResponse)
    def risk_queue(
        request: Request,
        branch: str = Query(default="", max_length=20),
        flag: str = Query(default="", max_length=50),
        q: str = Query(default="", max_length=50),
        date: str = Query(default="", max_length=10),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_risk_queue_page(
            engine,
            branch_code=branch,
            flag=flag,
            search=q,
            attendance_date=date,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        flag_counts = fetch_risk_flag_counts(engine, include_demo=include_demo)
        filters = {"branch": branch, "flag": flag, "q": q, "date": date, "include_demo": include_demo or None}
        return TEMPLATES.TemplateResponse(
            request=request,
            name="risk.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "risk",
                "page_title": "Cảnh báo bất thường",
                "pager": pager,
                "flag_counts": flag_counts,
                "branch": branch,
                "flag": flag,
                "q": q,
                "date": date,
                "include_demo": include_demo,
                "prev_url": _query_url("/risk", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/risk", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
                "prev_hx_url": _query_url("/partials/risk", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_hx_url": _query_url("/partials/risk", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/partials/risk", response_class=HTMLResponse)
    def risk_partial(
        request: Request,
        branch: str = Query(default="", max_length=20),
        flag: str = Query(default="", max_length=50),
        q: str = Query(default="", max_length=50),
        date: str = Query(default="", max_length=10),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_risk_queue_page(
            engine,
            branch_code=branch,
            flag=flag,
            search=q,
            attendance_date=date,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {"branch": branch, "flag": flag, "q": q, "date": date, "include_demo": include_demo or None}
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/risk_panel.html",
            context={
                "request": request,
                "user": user,
                "pager": pager,
                "prev_url": _query_url("/risk", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/risk", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
                "prev_hx_url": _query_url("/partials/risk", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_hx_url": _query_url("/partials/risk", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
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
        branch: str = Query(default="", max_length=20),
        q: str = Query(default="", max_length=50),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_directory_page(
            engine,
            branch_code=branch,
            search=q,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {"branch": branch, "q": q, "include_demo": include_demo or None}
        return TEMPLATES.TemplateResponse(
            request=request,
            name="directory.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "directory",
                "page_title": "Danh bạ nhân sự",
                "pager": pager,
                "branch": branch,
                "q": q,
                "include_demo": include_demo,
                "prev_url": _query_url("/directory", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/directory", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/summary", response_class=HTMLResponse)
    def employee_summary(
        request: Request,
        branch: str = Query(default="", max_length=20),
        q: str = Query(default="", max_length=50),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_employee_summary_page(
            engine,
            branch_code=branch,
            search=q,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {"branch": branch, "q": q, "include_demo": include_demo or None}
        return TEMPLATES.TemplateResponse(
            request=request,
            name="summary.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "summary",
                "page_title": "Tổng hợp theo NV",
                "pager": pager,
                "branch": branch,
                "q": q,
                "include_demo": include_demo,
                "prev_url": _query_url("/summary", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/summary", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/fraud", response_class=HTMLResponse)
    def fraud_review(
        request: Request,
        branch: str = Query(default="", max_length=20),
        tier: str = Query(default="", max_length=10),
        rclass: str = Query(default="", max_length=20),
        signal: str = Query(default="", max_length=40),
        q: str = Query(default="", max_length=50),
        page: int = Query(default=1, ge=1),
        # Strictly restricted to FOUNDER & HR (OPS_PAYROLL / EMPLOYEE get 403)
        user: PortalUser = Depends(require_roles("FOUNDER", "HR")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_fraud_signals_page(
            engine,
            branch_code=branch,
            risk_tier=tier,
            risk_class=rclass,
            signal=signal,
            search=q,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {"branch": branch, "tier": tier, "rclass": rclass, "signal": signal, "q": q}
        return TEMPLATES.TemplateResponse(
            request=request,
            name="fraud.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "fraud",
                "page_title": "Kiểm tra gian lận",
                "pager": pager,
                "tier_counts": fetch_fraud_tier_counts(engine),
                "patterns_30d": fetch_fraud_30d(engine, limit=20),
                "branch": branch,
                "tier": tier,
                "rclass": rclass,
                "signal": signal,
                "q": q,
                "prev_url": _query_url("/fraud", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/fraud", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
                "prev_hx_url": _query_url("/partials/fraud", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_hx_url": _query_url("/partials/fraud", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/partials/fraud", response_class=HTMLResponse)
    def fraud_partial(
        request: Request,
        branch: str = Query(default="", max_length=20),
        tier: str = Query(default="", max_length=10),
        rclass: str = Query(default="", max_length=20),
        signal: str = Query(default="", max_length=40),
        q: str = Query(default="", max_length=50),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_fraud_signals_page(
            engine,
            branch_code=branch,
            risk_tier=tier,
            risk_class=rclass,
            signal=signal,
            search=q,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {"branch": branch, "tier": tier, "rclass": rclass, "signal": signal, "q": q}
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/fraud_panel.html",
            context={
                "request": request,
                "user": user,
                "pager": pager,
                "prev_url": _query_url("/fraud", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/fraud", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
                "prev_hx_url": _query_url("/partials/fraud", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_hx_url": _query_url("/partials/fraud", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/rules", response_class=HTMLResponse)
    def business_rules(
        request: Request,
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
    ) -> HTMLResponse:
        return TEMPLATES.TemplateResponse(
            request=request,
            name="rules.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "rules",
                "page_title": "Quy tắc nghiệp vụ",
            },
        )

    return application


app = create_app()
