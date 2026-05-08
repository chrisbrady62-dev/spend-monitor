from pathlib import Path
from typing import Literal, Optional

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=PROJECT_ROOT / ".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    plaid_env: Literal["sandbox", "production"] = "sandbox"
    plaid_client_id: Optional[str] = None
    plaid_secret: Optional[str] = None

    anthropic_api_key: Optional[str] = None
    anthropic_model: str = "claude-sonnet-4-6"

    resend_api_key: Optional[str] = None
    resend_from: str = "onboarding@resend.dev"
    digest_to: str = "chrisbrady62@gmail.com"

    timezone: str = "America/Phoenix"
    large_purchase_threshold_usd: float = 200.0

    data_dir: Path = PROJECT_ROOT / "data"
    log_dir: Path = PROJECT_ROOT / "logs"

    fernet_key: Optional[str] = None

    @property
    def db_path(self) -> Path:
        return self.data_dir / "spend_monitor.db"


settings = Settings()
