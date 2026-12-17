from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url


class Settings(BaseSettings):
    """Configuración de la aplicación cargada desde variables de entorno y el archivo .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Aplicación y datos del portfolio
    app_name: str = "Portfolio RAG API"
    portfolio_owner_name: str = "Your Name"
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    max_upload_size_mb: int = Field(default=10, ge=1, le=100)
    trusted_proxy_count: int = Field(default=1, ge=0, le=10)

    # Autenticación de administrador
    admin_api_token: str = Field(default="", min_length=0)

    # Modelo LLM y embeddings de Google Gemini
    google_api_key: str = ""
    gemini_model: str = "gemini-2.5-flash-lite"
    gemini_embedding_model: str = "gemini-embedding-001"
    llm_temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    llm_max_output_tokens: int = Field(default=1024, ge=64, le=8192)

    # Parámetros de chunking y recuperación del RAG
    chunk_size: int = Field(default=1000, ge=100, le=10000)
    chunk_overlap: int = Field(default=200, ge=0, le=5000)
    retriever_k: int = Field(default=4, ge=1, le=20)
    max_question_chars: int = Field(default=1000, ge=50, le=10000)
    max_history_turns: int = Field(default=4, ge=0, le=20)

    # Base de datos PostgreSQL (Supabase Pooler o PostgreSQL local)
    database_url: str = ""
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_user: str = "rag_user"
    postgres_password: str = "rag_password"
    postgres_db: str = "rag_portfolio"
    postgres_sslmode: str = "prefer"
    db_use_transaction_pooler: bool = False
    run_migrations_on_startup: bool = True

    # Límites de requests y tokens por IP
    max_requests_per_ip: int = Field(default=20, ge=1)
    max_tokens_per_ip: int = Field(default=25000, ge=100)
    rate_limit_window_hours: int = Field(default=24, ge=1)

    # Almacenamiento (GCS / local) y base vectorial Chroma
    storage_backend: Literal["gcs", "local"] = "gcs"
    gcs_bucket_name: str = ""
    gcs_resources_prefix: str = "resources"
    gcs_chroma_snapshot_blob: str = "chroma_index/chroma_snapshot.tar.gz"
    local_storage_dir: str = "./local_storage"

    chroma_persist_dir: str = "/tmp/chroma_db"
    chroma_collection_name: str = "portfolio_knowledge"
    sync_chroma_with_storage: bool = True
    auto_index_on_empty_startup: bool = False

    @field_validator("chunk_overlap")
    @classmethod
    def validate_overlap(cls, value: int, info) -> int:
        chunk_size = info.data.get("chunk_size", 1000)
        if value >= chunk_size:
            raise ValueError("CHUNK_OVERLAP debe ser estrictamente menor que CHUNK_SIZE")
        return value

    @property
    def cors_origins_list(self) -> list[str]:
        origins = [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]
        return origins or ["*"]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_size_mb * 1024 * 1024

    def build_database_url(self) -> str | URL:
        """
        Construye la URL de conexión de SQLAlchemy para PostgreSQL (Supabase o local).

        Si se pega una URL estándar de Supabase (`postgresql://` o `postgres://`), se
        normaliza automáticamente al driver `postgresql+psycopg://` (psycopg v3).
        """
        raw_url = self.database_url.strip()
        if raw_url:
            if raw_url.startswith("postgres://"):
                return "postgresql+psycopg://" + raw_url[len("postgres://") :]
            if raw_url.startswith("postgresql://"):
                return "postgresql+psycopg://" + raw_url[len("postgresql://") :]
            return raw_url

        query: dict[str, str] = {}
        if self.postgres_sslmode.strip():
            query["sslmode"] = self.postgres_sslmode.strip()

        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
            query=query,
        )

    def is_transaction_pooler(self) -> bool:
        """Detecta si se está utilizando el Transaction Pooler de Supabase (puerto 6543)."""
        if self.db_use_transaction_pooler:
            return True
        parsed_url = make_url(self.build_database_url())
        return parsed_url.port == 6543


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Devuelve la instancia cacheada de configuración."""
    return Settings()
