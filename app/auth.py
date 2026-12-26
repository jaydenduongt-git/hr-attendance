"""Authentication and per-route RBAC guards (fail-closed)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status

from app.config import RoleCode, Settings, get_settings

VALID_ROLES: frozenset[str] = frozenset({"FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE"})


@dataclass(frozen=True)
class PortalUser:
    email: str
    role_code: RoleCode
    auth_source: str


def get_current_user(
    request: Request,
    settings: Settings = Depends(get_settings),
) -> PortalUser:
    """Resolve the caller identity strictly from server-side config (DevAuth) or IAP JWT.

    Client-supplied identity headers (e.g. X-User-Email, X-Dev-Role) are intentionally ignored.
    """
    if settings.auth_mode == "dev":
        if not settings.dev_auth_enabled_user:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Chưa đăng nhập.",
            )
        if settings.dev_user_role not in VALID_ROLES:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Vai trò không hợp lệ.",
            )
        return PortalUser(
            email=settings.dev_user_email,
            role_code=settings.dev_user_role,
            auth_source="DEV_LOCAL",
        )

    # IapAuth mode: fail closed until Week 5 IAP JWT signature verification is wired.
    iap_jwt = request.headers.get("X-Goog-IAP-JWT-Assertion", "").strip()
    if not iap_jwt:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Thiếu xác thực Google IAP.",
        )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Xác thực chữ ký IAP JWT chưa được kích hoạt trong bản nội bộ Tuần 3.",
    )


def require_roles(*allowed_roles: RoleCode) -> Callable[[PortalUser], PortalUser]:
    allowed = frozenset(allowed_roles)

    def _checker(user: PortalUser = Depends(get_current_user)) -> PortalUser:
        if user.role_code not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bạn không có quyền truy cập trang này.",
            )
        return user

    return _checker
