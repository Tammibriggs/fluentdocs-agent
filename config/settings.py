import os
from dotenv import load_dotenv
from pydantic_settings import BaseSettings

load_dotenv()


class Settings(BaseSettings):
    # MongoDB
    mongodb_uri: str = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    mongodb_db_name: str = os.getenv("MONGODB_DB_NAME", "fluentdocs")

    # Embedding Service
    embedding_service_url: str = os.getenv(
        "EMBEDDING_SERVICE_URL", "http://localhost:5000")

    # GitHub App
    github_app_id: str = os.getenv("GITHUB_APP_ID", "")
    github_private_key: str = os.getenv("GITHUB_PRIVATE_KEY", "")

    # QStash
    qstash_current_signing_key: str = os.getenv(
        "QSTASH_CURRENT_SIGNING_KEY", "")
    qstash_next_signing_key: str = os.getenv("QSTASH_NEXT_SIGNING_KEY", "")

    # Server
    port: int = int(os.getenv("PORT", "3001"))
    host: str = os.getenv("HOST", "0.0.0.0")
    env: str = os.getenv("ENV", "development")
    reload: bool = os.getenv("RELOAD", "true").lower(
    ) == "true" and env != "production"

    # Frontend URL for CORS
    frontend_url: str = os.getenv("FRONTEND_URL", "")

    # Encryption
    encryption_key: str = os.getenv("ENCRYPTION_KEY", "")

    class Config:
        env_file = ".env"


settings = Settings()
