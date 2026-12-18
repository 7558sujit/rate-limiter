from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/ratelimit"
    redis_url: str = "redis://localhost:6379/0"
    upstream_url: str = "http://localhost:9000"
    admin_token: str = "change-me"
    rule_cache_ttl: float = 5.0


settings = Settings()
