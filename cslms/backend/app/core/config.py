"""Runtime configuration (12-factor; all values from environment / .env)."""

from functools import lru_cache

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CSLMS_", env_file=".env", extra="ignore")

    environment: str = Field(default="development", pattern="^(development|test|staging|production)$")

    # Application role: NOT the table owner, no BYPASSRLS (spec §3.2, SEC-02).
    database_url: str = "postgresql+asyncpg://cslms_app:cslms_app@localhost:5432/cslms"
    # Owner role: used only by migrations / bootstrap.
    database_owner_url: str = "postgresql+asyncpg://cslms_owner:cslms_owner@localhost:5432/cslms"
    db_pool_size: int = 10                       # per API worker process
    db_max_overflow: int = 5                     # budget: workers x (pool + overflow) < max_connections
    db_statement_timeout_ms: int = 5000          # REP-06: max 5 s per query

    valkey_url: str | None = None                # optional in Phase 1

    jwt_secret: SecretStr = SecretStr("dev-only-change-me-dev-only-change-me-0123456789")
    jwt_issuer: str = "cslms"
    access_token_ttl_seconds: int = 900
    refresh_token_ttl_seconds: int = 14 * 24 * 3600
    # 32-byte urlsafe-base64 Fernet key for secrets at rest (MFA seeds, webhook secrets).
    data_encryption_key: SecretStr = SecretStr("ZGV2LW9ubHkta2V5LWNoYW5nZS1tZS0wMTIzNDU2Nzg=")

    login_rate_per_minute: int = 20               # per client IP (Valkey-backed when configured)
    webhook_rate_per_minute: int = 600
    export_max_rows: int = 10_000                 # REP-04 / REP-06
    login_max_failures: int = 5
    login_lockout_seconds: int = 900

    reopen_grace_days: int = 14                  # WF-05 / PORT-05
    ccb_required_voters: int = Field(default=3, ge=1, le=15)            # CCB quorum (N)
    ccb_default_threshold: str = Field(default="simple_majority", pattern="^(simple_majority|unanimous)$")
    sla_default_priority: str = Field(default="p3", pattern="^p[1-4]$")   # used until triage sets one

    # Notifications (NOT-01). Empty smtp_host => e-mails are recorded but not sent.
    smtp_host: str = ""
    smtp_port: int = 25
    smtp_username: str = ""
    smtp_password: SecretStr = SecretStr("")
    smtp_starttls: bool = False
    mail_from: str = "cslms@localhost"
    portal_base_url: str = "http://localhost:5173"
    webhook_allow_private_targets: bool = False   # SSRF guard
    # SSO (Phase 8.1). Development/test only: allow http:// and private-network issuers (local mock IdP).
    sso_allow_insecure_issuers: bool = False
    sso_http_timeout_seconds: float = 8.0
    # Phase 9.5 e-mail-to-ticket. Empty secret = feature disabled.
    inbound_mail_secret: SecretStr = SecretStr("")
    inbound_default_project: str = ""            # project key used when the address has no +KEY tag
    inbound_require_sender_auth: bool = True     # provider must report DKIM or SPF pass (anti-spoofing)
    worker_poll_seconds: float = 2.0
    sla_tick_seconds: float = 30.0

    # Attachments (COM-03)
    attachment_scan: str = Field(default="none", pattern="^(none|clamav)$")
    clamav_host: str = "clamav"
    clamav_port: int = 3310
    page_size_max: int = 100                     # REP-06
    storage_path: str = "./var/storage"
    max_upload_bytes: int = 25 * 1024 * 1024

    cors_origins: list[str] = []

    @field_validator("jwt_secret")
    @classmethod
    def _secret_strength(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 32:
            raise ValueError("CSLMS_JWT_SECRET must be at least 32 characters")
        return v

    @property
    def is_production(self) -> bool:
        return self.environment == "production"

    def assert_safe_for_production(self) -> None:
        if not self.is_production:
            return
        if "dev-only" in self.jwt_secret.get_secret_value() or "ZGV2LW9ubHk" in self.data_encryption_key.get_secret_value():
            raise RuntimeError("Development secrets must not be used in production")
        if self.sso_allow_insecure_issuers:
            raise RuntimeError("CSLMS_SSO_ALLOW_INSECURE_ISSUERS must not be enabled in production")


@lru_cache
def get_settings() -> Settings:
    return Settings()
