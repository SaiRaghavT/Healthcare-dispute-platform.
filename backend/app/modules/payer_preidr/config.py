from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import SecretStr


class Settings(BaseSettings):
    app_name: str = "Pre-IDR Payer Engine"
    environment: str = "development"
    database_url: str = ""
    py07_database_url: SecretStr | None = None
    py08_database_url: SecretStr | None = None
    py11_database_url: SecretStr | None = None
    py12_database_url: SecretStr | None = None
    py13_database_url: SecretStr | None = None
    py15_database_url: SecretStr | None = None
    py16_database_url: SecretStr | None = None
    py07_grant_admin_database_url: SecretStr | None = None
    py07_jwt_issuer: str | None = None
    py07_jwt_audience: str | None = None
    py07_jwt_algorithms: tuple[str, ...] = ()
    py07_jwt_verification_key: SecretStr | None = None
    py07_jwt_key_id: str | None = None
    cors_origins: str = "http://localhost:5173"
    jwt_secret: str = ""
    model_config = SettingsConfigDict(env_file=Path(__file__).resolve().parents[4] / ".env", extra="ignore")

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


settings = Settings()
