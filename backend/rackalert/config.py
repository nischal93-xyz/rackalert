"""Runtime configuration, loaded from environment variables (prefix ``RACKALERT_``).

No secret has a default value: ``scripts/bootstrap_dev.py`` writes a local ``.env``.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RACKALERT_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    env: str = "dev"
    database_url: str = "sqlite:///./rackalert.db"

    # --- secrets (required, never defaulted) ---------------------------------
    data_key: SecretStr = Field(..., description="Fernet key used to encrypt TOTP secrets at rest")
    vapid_private_key: SecretStr | None = None
    vapid_public_key: str | None = None
    vapid_subject: str = "mailto:oncall@example.invalid"
    webhook_secret: SecretStr | None = None

    # --- sessions / cookies -----------------------------------------------------
    session_cookie: str = "ra_session"
    csrf_cookie: str = "ra_csrf"
    cookie_secure: bool = True
    session_idle_minutes: int = 8 * 60
    session_absolute_hours: int = 24
    allow_signup: bool = True
    # When set, self-service signup also requires this invite code (for public hosts).
    signup_code: SecretStr | None = None
    # Reverse proxies in front of the API that append to X-Forwarded-For (0 = trust none).
    trusted_proxy_hops: int = 0

    @field_validator("signup_code", mode="before")
    @classmethod
    def _blank_signup_code_is_none(cls, v):
        # An empty RACKALERT_SIGNUP_CODE= line means "no invite code", not "empty code".
        return None if isinstance(v, str) and not v.strip() else v

    # --- argon2id (RFC 9106 second recommended profile by default) -------------
    argon2_time_cost: int = 3
    argon2_memory_kib: int = 64 * 1024
    argon2_parallelism: int = 4

    # --- rate limits ------------------------------------------------------------
    login_max_per_minute: int = 5
    totp_max_failures: int = 5
    totp_lockout_seconds: int = 300

    # --- step-up ----------------------------------------------------------------
    totp_issuer: str = "RackAlert"
    step_up_priorities: list[int] = [1]

    # --- messaging (Slice 3+) ----------------------------------------------------
    mqtt_enabled: bool = False
    mqtt_host: str = "localhost"
    mqtt_port: int = 1883
    mqtt_username: str | None = None
    mqtt_password: SecretStr | None = None
    mqtt_topic_prefix: str = "rackalert"
    engine_tick_seconds: float = 0.5

    # --- notifications (Slice 4) -------------------------------------------------
    ntfy_base_url: str | None = None
    ntfy_topic: str | None = None
    webhook_url: str | None = None
    # Absolute URL users open (used for ntfy/webhook links). Empty = relative links only;
    # Web Push resolves relative links against the origin the phone installed the app from.
    public_base_url: str = ""

    # --- simulator ----------------------------------------------------------------
    simulator_url: str = "http://localhost:8100"
    simulator_token: SecretStr | None = None
    # Run the simulator inside the API process (no broker needed) when MQTT is disabled.
    embedded_simulator: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
