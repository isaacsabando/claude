"""Configuración de infraestructura (credenciales, URLs, rutas) vía variables de entorno.

La configuración de negocio (perfil de empresa, pesos de scoring, fuentes) vive en YAML
(`config/`) y puede sobrescribirse desde la tabla `app_settings` (UI / API).
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="FR_", env_file=".env", extra="ignore", env_ignore_empty=True)

    database_url: str = "postgresql+psycopg://funding:funding@localhost:5432/funding_radar"
    config_dir: Path = Path("config")
    data_dir: Path = Path("data")  # evidencias (documentos descargados) y caché HTTP

    # HTTP
    user_agent: str = "FundingRadar/0.1 (+vigilancia de convocatorias; contacto en FR_CONTACT_URL)"
    contact_url: str = ""
    http_timeout_s: float = 30.0
    http_max_retries: int = 4
    http_max_bytes: int = 30 * 1024 * 1024  # tamaño máximo de una descarga (memoria acotada)
    default_min_interval_s: float = 1.5  # intervalo mínimo entre peticiones al mismo host
    cache_ttl_s: int = 6 * 3600
    respect_robots_txt: bool = True

    # IA (opcional). Sin proveedor configurado se usa extracción determinista por reglas.
    llm_provider: str = Field("none", description="none | anthropic | openai")
    llm_model: str = ""
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None  # permite proveedores compatibles (Azure, Mistral, local...)
    llm_max_input_chars: int = 60_000

    # Búsqueda web para Source Discovery (opcional)
    search_provider: str = Field("none", description="none | brave | serpapi")
    brave_api_key: SecretStr | None = None
    serpapi_api_key: SecretStr | None = None

    # Notificaciones
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    notify_emails: str = ""  # separados por comas
    slack_webhook_url: SecretStr | None = None

    # Planificador
    scheduler_timezone: str = "Europe/Madrid"
    crawl_cron: str = "0 6,14 * * *"
    digest_cron: str = "0 8 * * mon"
    deadline_alert_cron: str = "30 7 * * *"

    api_base_url: str = "http://localhost:8000"
    api_token: SecretStr | None = None  # si se define, la API exige cabecera X-API-Key


@lru_cache
def get_settings() -> Settings:
    return Settings()
