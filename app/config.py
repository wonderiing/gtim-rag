from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    DATABASE_URL: str
    OPENAI_API_KEY: str
    OPENAI_CHAT_MODEL: str
    OPENAI_EMBEDDING_MODEL: str

    QDRANT_URL: str
    QDRANT_COLLECTION: str
    QDRANT_API_KEY: str | None = None

    API_KEYS: dict[str, str]

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()
