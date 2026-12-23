from __future__ import annotations

from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_host: str = "0.0.0.0"
    app_port: int = 8000

    database_url: str = "sqlite:///./app.db"

    jwt_secret: str = Field(min_length=1)
    # One shared secret signs and checks tokens, so only the HMAC algorithms make sense.
    jwt_alg: Literal["HS256", "HS384", "HS512"] = "HS256"
    jwt_expires_min: int = 1440

    admin_login: str = Field(min_length=1)
    admin_password: str = Field(min_length=1)

    cors_origins: str = ""

    # Addresses of reverse proxies whose X-Forwarded-For is believed, comma separated.
    trusted_proxies: str = ""

    anomaly_zscore: float = 2.0
    anomaly_min_samples: int = 3

    @property
    def cors_origin_list(self) -> list[str]:
        if not self.cors_origins:
            return []
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
