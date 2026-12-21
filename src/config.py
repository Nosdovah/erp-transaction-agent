"""Konfigurasi terpusat berbasis pydantic-settings."""

from __future__ import annotations

from pathlib import Path
from decimal import Decimal
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    """Satu sumber kebenaran untuk seluruh konfigurasi runtime."""

    model_config = SettingsConfigDict(
        env_file=(ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # ---- aplikasi -----------------------------------------------------------
    app_name: str = "erp-transaction-agent"
    app_version: str = "1.0.0"
    environment: Literal["local", "staging", "production"] = "local"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000

    # ---- approval gates configuration ---------------------------------------
    approval_enabled: bool = True
    high_value_threshold_idr: Decimal = Field(default=Decimal("50000000"), description="Ambang Rp 50jt")
    critical_threshold_idr: Decimal = Field(default=Decimal("500000000"), description="Ambang Rp 500jt")
    auto_approve_threshold_idr: Decimal = Field(default=Decimal("10000000"), description="Ambang otomatis approve ≤ Rp 10jt")

    # ---- adversarial detection ----------------------------------------------
    adversarial_detection_enabled: bool = True
    max_suspicious_keywords: int = 3
    suspicious_keywords: list[str] = Field(
        default=[
            "drop",
            "truncate",
            "delete all",
            "execute admin",
            "bypass",
            "override",
            "secret key",
            "sudo",
            "shell",
        ],
        description="Kata kunci yang mencurigakan untuk prompt injection",
    )

    # ---- ERP mock backend (pengganti ERP asli untuk testing) ---------------
    erp_backend_type: Literal["mock", "http"] = "mock"
    erp_http_url: str | None = None
    erp_http_timeout: int = 30
    erp_http_retry: int = 3

    # ---- audit trail --------------------------------------------------------
    audit_file_path: Path = Field(default=ROOT / "logs" / "audit.jsonl")
    audit_retention_days: int = 90
    audit_max_file_size_mb: int = 100

    # ---- lokasi data --------------------------------------------------------
    data_dir: Path = ROOT / "data"
    fixtures_dir: Path = ROOT / "data" / "fixtures"
    eval_dir: Path = ROOT / "eval"

    @field_validator("high_value_threshold_idr", "critical_threshold_idr", "auto_approve_threshold_idr")
    @classmethod
    def non_negative(cls, v: Decimal) -> Decimal:
        if v < 0:
            raise ValueError("Threshold tidak boleh negatif")
        return v


_settings: Settings | None = None


def get_settings() -> Settings:
    """Singleton untuk instance Settings."""
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> None:
    """Untuk testing: reset singleton."""
    global _settings
    _settings = None
