"""App settings, read from the environment and `.env`."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)

    # OpenAI
    openai_api_key: str = ""
    openai_model: str = ""
    openai_temperature: float | None = None
    ai_concurrency: int = 4

    # App
    secret_key: str = "dev-secret-change-me"
    base_url: str = "http://localhost:8000"
    data_dir: Path = Path("data")
    database_url: str = ""
    max_upload_mb: int = 10
    low_confidence: float = 0.6

    # First admin
    admin_email: str = "admin@casebook.local"
    admin_password: str = "admin12345"
    admin_name: str = "Admin"

    # Mail
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = "casebook@localhost"
    smtp_tls: bool = True

    @property
    def ai_enabled(self) -> bool:
        return bool(self.openai_api_key and self.openai_model)

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite:///{self.data_dir / 'casebook.sqlite'}"

    @property
    def checkpoint_path(self) -> Path:
        return self.data_dir / "checkpoints.sqlite"

    @property
    def upload_dir(self) -> Path:
        return self.data_dir / "uploads"


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
