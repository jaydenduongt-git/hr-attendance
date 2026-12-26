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
    ALL_BRANCHES,
    ALL_MONTHS,
    ALL_YEARS,
    DEFAULT_PAGE_SIZE,
    fetch_adjustments,
    fetch_branch_summary,
    fetch_cockpit,
    fetch_daily_attendance_page,
    fetch_directory_page,
    fetch_employee_autocomplete,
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

ALL_TIERS: tuple[str, ...] = ("HIGH", "MED", "LOW")
ALL_RISK_CLASSES: tuple[str, ...] = ("FRAUD_REVIEW", "POLICY_REVIEW", "ERROR")
ALL_SIGNALS: tuple[tuple[str, str], ...] = (
    ("DEVICE_VELOCITY", "DEVICE_VELOCITY (+35)"),
    ("TX_PUNCH_PADDING", "TX_PUNCH_PADDING (+30)"),
    ("FIXED10H_THIN", "FIXED10H_THIN (+30)"),
    ("CO_PUNCH_PAIR", "CO_PUNCH_PAIR (+20)"),
    ("BR002_EXCESS_OR_MISSING", "BR002_EXCESS_OR_MISSING (+20)"),
    ("DEBOUNCE_EDGE", "DEBOUNCE_EDGE (+15)"),
)


def _query_url(base_path: str, **params: Any) -> str:
    clean: dict[str, Any] = {}
    for k, v in params.items():
        if v in ("", None, False) or v == []:
            continue
        clean[k] = v
    return f"{base_path}?{urlencode(clean, doseq=True)}" if clean else base_path


def _build_active_filters(base_path: str, params: dict[str, Any]) -> list[dict[str, str]]:
    """Build removable chip descriptors for every currently active filter."""
    label_map = {
        "branch": "Chi nhánh",
        "flag": "Cờ",
        "tier": "Mức",
        "rclass": "Loại",
        "signal": "Tín hiệu",
        "year": "Năm",
        "month": "Tháng",
        "start_date": "Từ ngày",
        "end_date": "Đến ngày",
        "q": "Tìm",
        "include_demo": "Dữ liệu mẫu",
    }
    chips: list[dict[str, str]] = []
    for key, val in params.items():
        if val in ("", None, False) or val == []:
            continue
        label = label_map.get(key, key)
        if isinstance(val, list):
            for item in val:
                remaining = [x for x in val if x != item]
                next_params = {**params, key: remaining}
                display = f"T{item}" if key == "month" else str(item)
                chips.append({"label": label, "value": display, "remove_url": _query_url(base_path, **next_params)})
        elif key == "include_demo":
            next_params = {**params, key: None}
            chips.append({"label": label, "value": "Đang hiện", "remove_url": _query_url(base_path, **next_params)})
        else:
            next_params = {**params, key: None}
            chips.append({"label": label, "value": str(val), "remove_url": _query_url(base_path, **next_params)})
    return chips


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
        branch: list[str] = Query(default=[]),
        q: str = Query(default="", max_length=50),
        start_date: str = Query(default="", max_length=10),
        end_date: str = Query(default="", max_length=10),
        year: list[int] = Query(default=[]),
        month: list[int] = Query(default=[]),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_daily_attendance_page(
            engine,
            branches=branch,
            search=q,
            start_date=start_date,
            end_date=end_date,
            years=year,
            months=month,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {
            "branch": branch,
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "year": year,
            "month": month,
            "include_demo": include_demo or None,
        }
        context: dict[str, Any] = {
            "request": request,
            "user": user,
            "active_nav": "workhours",
            "page_title": "Giờ công hàng ngày",
            "pager": pager,
            "all_branches": ALL_BRANCHES,
            "all_years": ALL_YEARS,
            "all_months": ALL_MONTHS,
            "selected_branches": branch,
            "selected_years": [str(y) for y in year],
            "selected_months": [str(m) for m in month],
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "include_demo": include_demo,
            "active_filters": _build_active_filters("/workhours", filters),
            "clear_url": "/workhours",
            "prev_url": _query_url("/workhours", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
            "next_url": _query_url("/workhours", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            "prev_hx_url": _query_url("/partials/workhours", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
            "next_hx_url": _query_url("/partials/workhours", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
        }
        return TEMPLATES.TemplateResponse(request=request, name="workhours.html", context=context)

    @application.get("/partials/workhours", response_class=HTMLResponse)
    def workhours_partial(
        request: Request,
        branch: list[str] = Query(default=[]),
        q: str = Query(default="", max_length=50),
        start_date: str = Query(default="", max_length=10),
        end_date: str = Query(default="", max_length=10),
        year: list[int] = Query(default=[]),
        month: list[int] = Query(default=[]),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_daily_attendance_page(
            engine,
            branches=branch,
            search=q,
            start_date=start_date,
            end_date=end_date,
            years=year,
            months=month,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {
            "branch": branch,
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "year": year,
            "month": month,
            "include_demo": include_demo or None,
        }
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/workhours_panel.html",
            context={
                "request": request,
                "user": user,
                "pager": pager,
                "active_filters": _build_active_filters("/workhours", filters),
                "clear_url": "/workhours",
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
        start_date: str = Query(default="", max_length=10),
        end_date: str = Query(default="", max_length=10),
        year: list[int] = Query(default=[]),
        month: list[int] = Query(default=[]),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_daily_attendance_page(
            engine,
            search=q,
            start_date=start_date,
            end_date=end_date,
            years=year,
            months=month,
            include_demo=include_demo,
            page=page,
            page_size=50,
        )
        filters = {
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "year": year,
            "month": month,
            "include_demo": include_demo or None,
        }
        return TEMPLATES.TemplateResponse(
            request=request,
            name="rule_trace.html",
            context={
                "request": request,
                "user": user,
                "active_nav": "rule_trace",
                "page_title": "Giải trình quy tắc",
                "pager": pager,
                "all_years": ALL_YEARS,
                "all_months": ALL_MONTHS,
                "selected_years": [str(y) for y in year],
                "selected_months": [str(m) for m in month],
                "start_date": start_date,
                "end_date": end_date,
                "q": q,
                "include_demo": include_demo,
                "active_filters": _build_active_filters("/rule-trace", filters),
                "clear_url": "/rule-trace",
                "prev_url": _query_url("/rule-trace", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/rule-trace", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/risk", response_class=HTMLResponse)
    def risk_queue(
        request: Request,
        branch: list[str] = Query(default=[]),
        flag: list[str] = Query(default=[]),
        q: str = Query(default="", max_length=50),
        start_date: str = Query(default="", max_length=10),
        end_date: str = Query(default="", max_length=10),
        year: list[int] = Query(default=[]),
        month: list[int] = Query(default=[]),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_risk_queue_page(
            engine,
            branches=branch,
            flags=flag,
            search=q,
            start_date=start_date,
            end_date=end_date,
            years=year,
            months=month,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        flag_counts = fetch_risk_flag_counts(engine, include_demo=include_demo)
        filters = {
            "branch": branch,
            "flag": flag,
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "year": year,
            "month": month,
            "include_demo": include_demo or None,
        }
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
                "all_branches": ALL_BRANCHES,
                "all_years": ALL_YEARS,
                "all_months": ALL_MONTHS,
                "selected_branches": branch,
                "selected_flags": flag,
                "selected_years": [str(y) for y in year],
                "selected_months": [str(m) for m in month],
                "q": q,
                "start_date": start_date,
                "end_date": end_date,
                "include_demo": include_demo,
                "active_filters": _build_active_filters("/risk", filters),
                "clear_url": "/risk",
                "prev_url": _query_url("/risk", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/risk", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
                "prev_hx_url": _query_url("/partials/risk", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_hx_url": _query_url("/partials/risk", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/partials/risk", response_class=HTMLResponse)
    def risk_partial(
        request: Request,
        branch: list[str] = Query(default=[]),
        flag: list[str] = Query(default=[]),
        q: str = Query(default="", max_length=50),
        start_date: str = Query(default="", max_length=10),
        end_date: str = Query(default="", max_length=10),
        year: list[int] = Query(default=[]),
        month: list[int] = Query(default=[]),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_risk_queue_page(
            engine,
            branches=branch,
            flags=flag,
            search=q,
            start_date=start_date,
            end_date=end_date,
            years=year,
            months=month,
            include_demo=include_demo,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {
            "branch": branch,
            "flag": flag,
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "year": year,
            "month": month,
            "include_demo": include_demo or None,
        }
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/risk_panel.html",
            context={
                "request": request,
                "user": user,
                "pager": pager,
                "active_filters": _build_active_filters("/risk", filters),
                "clear_url": "/risk",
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
        branch: list[str] = Query(default=[]),
        q: str = Query(default="", max_length=50),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_directory_page(
            engine,
            branches=branch,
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
                "all_branches": ALL_BRANCHES,
                "selected_branches": branch,
                "q": q,
                "include_demo": include_demo,
                "active_filters": _build_active_filters("/directory", filters),
                "clear_url": "/directory",
                "prev_url": _query_url("/directory", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/directory", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/summary", response_class=HTMLResponse)
    def employee_summary(
        request: Request,
        branch: list[str] = Query(default=[]),
        q: str = Query(default="", max_length=50),
        include_demo: bool = Query(default=False),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_employee_summary_page(
            engine,
            branches=branch,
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
                "all_branches": ALL_BRANCHES,
                "selected_branches": branch,
                "q": q,
                "include_demo": include_demo,
                "active_filters": _build_active_filters("/summary", filters),
                "clear_url": "/summary",
                "prev_url": _query_url("/summary", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/summary", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/fraud", response_class=HTMLResponse)
    def fraud_review(
        request: Request,
        branch: list[str] = Query(default=[]),
        tier: list[str] = Query(default=[]),
        rclass: list[str] = Query(default=[]),
        signal: list[str] = Query(default=[]),
        q: str = Query(default="", max_length=50),
        start_date: str = Query(default="", max_length=10),
        end_date: str = Query(default="", max_length=10),
        year: list[int] = Query(default=[]),
        month: list[int] = Query(default=[]),
        page: int = Query(default=1, ge=1),
        # Strictly restricted to FOUNDER & HR (OPS_PAYROLL / EMPLOYEE get 403)
        user: PortalUser = Depends(require_roles("FOUNDER", "HR")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_fraud_signals_page(
            engine,
            branches=branch,
            tiers=tier,
            rclasses=rclass,
            signals=signal,
            search=q,
            start_date=start_date,
            end_date=end_date,
            years=year,
            months=month,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {
            "branch": branch,
            "tier": tier,
            "rclass": rclass,
            "signal": signal,
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "year": year,
            "month": month,
        }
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
                "all_branches": ALL_BRANCHES,
                "all_tiers": ALL_TIERS,
                "all_classes": ALL_RISK_CLASSES,
                "all_signals": ALL_SIGNALS,
                "all_years": ALL_YEARS,
                "all_months": ALL_MONTHS,
                "selected_branches": branch,
                "selected_tiers": tier,
                "selected_classes": rclass,
                "selected_signals": signal,
                "selected_years": [str(y) for y in year],
                "selected_months": [str(m) for m in month],
                "start_date": start_date,
                "end_date": end_date,
                "q": q,
                "active_filters": _build_active_filters("/fraud", filters),
                "clear_url": "/fraud",
                "prev_url": _query_url("/fraud", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/fraud", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
                "prev_hx_url": _query_url("/partials/fraud", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_hx_url": _query_url("/partials/fraud", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/partials/fraud", response_class=HTMLResponse)
    def fraud_partial(
        request: Request,
        branch: list[str] = Query(default=[]),
        tier: list[str] = Query(default=[]),
        rclass: list[str] = Query(default=[]),
        signal: list[str] = Query(default=[]),
        q: str = Query(default="", max_length=50),
        start_date: str = Query(default="", max_length=10),
        end_date: str = Query(default="", max_length=10),
        year: list[int] = Query(default=[]),
        month: list[int] = Query(default=[]),
        page: int = Query(default=1, ge=1),
        user: PortalUser = Depends(require_roles("FOUNDER", "HR")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        pager = fetch_fraud_signals_page(
            engine,
            branches=branch,
            tiers=tier,
            rclasses=rclass,
            signals=signal,
            search=q,
            start_date=start_date,
            end_date=end_date,
            years=year,
            months=month,
            page=page,
            page_size=DEFAULT_PAGE_SIZE,
        )
        filters = {
            "branch": branch,
            "tier": tier,
            "rclass": rclass,
            "signal": signal,
            "q": q,
            "start_date": start_date,
            "end_date": end_date,
            "year": year,
            "month": month,
        }
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/fraud_panel.html",
            context={
                "request": request,
                "user": user,
                "pager": pager,
                "active_filters": _build_active_filters("/fraud", filters),
                "clear_url": "/fraud",
                "prev_url": _query_url("/fraud", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_url": _query_url("/fraud", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
                "prev_hx_url": _query_url("/partials/fraud", page=pager["page"] - 1, **filters) if pager["has_prev"] else "",
                "next_hx_url": _query_url("/partials/fraud", page=pager["page"] + 1, **filters) if pager["has_next"] else "",
            },
        )

    @application.get("/partials/employee-options", response_class=HTMLResponse)
    def employee_options(
        request: Request,
        q: str = Query(default="", max_length=50),
        include_demo: bool = Query(default=False),
        # Strictly restricted to prevent staff enumeration by EMPLOYEE role.
        user: PortalUser = Depends(require_roles("FOUNDER", "HR", "OPS_PAYROLL")),
        engine: Engine = Depends(get_engine),
    ) -> HTMLResponse:
        items = fetch_employee_autocomplete(engine, query=q, include_demo=include_demo, limit=12)
        return TEMPLATES.TemplateResponse(
            request=request,
            name="partials/employee_options.html",
            context={"request": request, "user": user, "items": items},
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
