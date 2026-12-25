import os


class Settings:
    """Environment-driven settings. Defaults are local-dev only and labelled as such."""

    def __init__(self) -> None:
        # Postgres in docker compose; SQLite fallback for zero-dependency local runs/tests.
        self.database_url: str = os.getenv("DATABASE_URL", "sqlite:///./enterprise.db")
        self.redis_url: str | None = os.getenv("REDIS_URL") or None
        # Demo secret: MUST be overridden outside local development.
        self.auth_secret: str = os.getenv("AUTH_SECRET", "dev-only-change-me")
        self.token_ttl_seconds: int = int(os.getenv("TOKEN_TTL_SECONDS", "3600"))
        self.cors_origins: list[str] = [
            o.strip()
            for o in os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")
            if o.strip()
        ]

    @property
    def database_kind(self) -> str:
        if self.database_url.startswith("postgresql"):
            return "postgres"
        if self.database_url.startswith("sqlite"):
            return "sqlite-fallback"
        return "other"


settings = Settings()
