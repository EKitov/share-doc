"""Application configuration loaded from environment variables."""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings validated via Pydantic.

    Attributes:
        postgres_user: Database username.
        postgres_password: Database password.
        postgres_db: Database name.
        postgres_host: Database host address.
        postgres_port: Database port number.
        log_level: Root logging level.
        jwt_secret_key: Secret key used to sign JWT tokens.
        jwt_algorithm: Cryptographic algorithm for JWT signing.
        access_token_expire_minutes: Token lifetime in minutes.
        cookie_secure: Whether auth cookies require HTTPS.
    """

    postgres_user: str = "postgres"
    postgres_password: str = "123456"
    postgres_db: str = "share_doc"
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    log_level: str = "INFO"

    jwt_secret_key: str = "dev-secret-key-change-me"
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 1440
    cookie_secure: bool = False

    storage_dir: str = "documents"
    max_upload_size_bytes: int = 10 * 1024 * 1024  # 10 МБ
    presence_timeout_seconds: int = 45

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @property
    def database_url(self) -> str:
        """Build the asynchronous PostgreSQL connection URL.

        Returns:
            SQLAlchemy-compatible asyncpg connection string.
        """
        return (
            f"postgresql+asyncpg://{self.postgres_user}:{self.postgres_password}"
            f"@{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )


settings = Settings()