"""Configuración leída de variables de entorno (archivo .env)."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path

try:  # en el contenedor las variables llegan por env_file; en local se usa .env
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass


def _env(name: str, default: str | None = None, required: bool = False) -> str:
    value = os.environ.get(name, default)
    if required and not value:
        raise RuntimeError(f"Falta la variable de entorno {name}")
    return value or ""


@dataclass(frozen=True)
class Settings:
    siugj_user: str
    siugj_password: str
    smtp_host: str
    smtp_port: int
    smtp_user: str
    smtp_password: str
    mail_from: str
    mail_to: list[str]
    data_dir: Path
    timezone: str = "America/Bogota"
    cron_days: str = "mon-fri"
    cron_hours: str = "8-18"
    run_on_start: bool = True
    failure_alert_threshold: int = 3
    attach_pdfs: bool = True
    attach_max_file_mb: float = 10
    attach_max_total_mb: float = 15
    mcp_token: str = ""
    mcp_port: int = 8000
    base_url: str = "https://siugj.ramajudicial.gov.co"
    request_timeout_ms: int = 60_000
    extra: dict = field(default_factory=dict)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "siugj.db"

    @property
    def lock_path(self) -> Path:
        return self.data_dir / "consulta.lock"

    @property
    def heartbeat_path(self) -> Path:
        return self.data_dir / "heartbeat"

    @property
    def credentials_fingerprint(self) -> str:
        """Huella de las credenciales: permite desbloquear al cambiarlas sin guardarlas."""
        raw = f"{self.siugj_user}\0{self.siugj_password}".encode()
        return hashlib.sha256(raw).hexdigest()[:16]


def load_settings() -> Settings:
    return Settings(
        siugj_user=_env("SIUGJ_USER", required=True),
        siugj_password=_env("SIUGJ_PASSWORD", required=True),
        smtp_host=_env("SMTP_HOST", required=True),
        smtp_port=int(_env("SMTP_PORT", "587")),
        smtp_user=_env("SMTP_USER"),
        smtp_password=_env("SMTP_PASSWORD"),
        mail_from=_env("MAIL_FROM") or _env("SMTP_USER"),
        mail_to=[m.strip() for m in _env("MAIL_TO", required=True).split(",") if m.strip()],
        data_dir=Path(_env("DATA_DIR", "./data")),
        timezone=_env("TZ", "America/Bogota"),
        cron_days=_env("CRON_DAYS", "mon-fri"),
        cron_hours=_env("CRON_HOURS", "8-18"),
        run_on_start=_env("RUN_ON_START", "true").lower() in ("1", "true", "si", "yes"),
        failure_alert_threshold=int(_env("FAILURE_ALERT_THRESHOLD", "3")),
        attach_pdfs=_env("ATTACH_PDFS", "true").lower() in ("1", "true", "si", "yes"),
        attach_max_file_mb=float(_env("ATTACH_MAX_FILE_MB", "10")),
        attach_max_total_mb=float(_env("ATTACH_MAX_TOTAL_MB", "15")),
        mcp_token=_env("MCP_TOKEN"),
        mcp_port=int(_env("MCP_PORT", "8000")),
    )
