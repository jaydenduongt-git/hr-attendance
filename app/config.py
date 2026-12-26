"""Validated portal settings with fail-closed DevAuth startup guards."""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
RoleCode = Literal["FOUNDER", "HR", "OPS_PAYROLL", "EMPLOYEE"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_env: str = "local"
    base_url: str = "http://127.0.0.1:8080"
    bind_host: str = "127.0.0.1"
    bind_port: int = 8080
    tz: str = "Asia/Ho_Chi_Minh"

    database_url: str = "postgresql+psycopg2://hr_portal_ro@127.0.0.1:5436/pmk_hr_local"

    auth_mode: Literal["dev", "iap"] = "dev"
    iap_expected_audience: str = ""

    # Server-side local DevAuth identity (client headers are NEVER trusted).
    dev_user_email: str = "founder@local.pmk"
    dev_user_role: RoleCode = "FOUNDER"
    dev_auth_enabled_user: bool = True

    def validate_startup_security(self) -> None:
        """Fail closed when DevAuth is used outside a strict local loopback environment."""
        if self.auth_mode == "dev":
            if "K_SERVICE" in os.environ:
                raise RuntimeError("DevAuth refused to start: K_SERVICE environment variable is present.")
            if self.app_env != "local":
                raise RuntimeError(f"DevAuth refused to start: APP_ENV must be 'local', got {self.app_env!r}.")
            if self.bind_host not in LOOPBACK_HOSTS:
                raise RuntimeError(f"DevAuth refused to start: non-loopback bind host {self.bind_host!r}.")
        elif self.auth_mode == "iap":
            if not self.iap_expected_audience.strip():
                raise RuntimeError("IapAuth refused to start: IAP_EXPECTED_AUDIENCE must be configured.")
        else:
            raise RuntimeError(f"Unsupported AUTH_MODE: {self.auth_mode!r}.")


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()
