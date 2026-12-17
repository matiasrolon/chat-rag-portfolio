from sqlalchemy.pool import NullPool

from app.config import Settings
from app.db.database import create_db_engine


def test_supabase_session_pooler_url_normalization() -> None:
    """Verifica la normalización de una URL estándar de Supabase Session Pooler (puerto 5432)."""
    settings = Settings(
        _env_file=None,
        database_url=(
            "postgresql://postgres.projref:secret@aws-0-us-east-1.pooler.supabase.com:5432/"
            "postgres?sslmode=require"
        )
    )
    resolved_url = str(settings.build_database_url())
    assert resolved_url.startswith("postgresql+psycopg://")
    assert "sslmode=require" in resolved_url
    assert settings.is_transaction_pooler() is False


def test_supabase_transaction_pooler_uses_null_pool() -> None:
    """Verifica que el puerto 6543 de Supabase active NullPool y desactive prepared statements."""
    settings = Settings(
        _env_file=None,
        database_url=(
            "postgres://postgres.projref:secret@aws-0-us-east-1.pooler.supabase.com:6543/"
            "postgres?sslmode=require"
        )
    )
    resolved_url = str(settings.build_database_url())
    assert resolved_url.startswith("postgresql+psycopg://")
    assert settings.is_transaction_pooler() is True

    engine = create_db_engine(settings)
    try:
        assert isinstance(engine.pool, NullPool)
    finally:
        engine.dispose()


def test_postgres_individual_parameters_build_url() -> None:
    """Verifica la construcción de la URL desde variables POSTGRES_* cuando DATABASE_URL está vacía."""
    settings = Settings(
        _env_file=None,
        database_url="",
        postgres_host="localhost",
        postgres_port=5432,
        postgres_user="rag_user",
        postgres_password="rag_password",
        postgres_db="rag_portfolio",
        postgres_sslmode="disable",
    )
    resolved_url = str(settings.build_database_url())
    assert resolved_url.startswith("postgresql+psycopg://rag_user:")
    assert "@localhost:5432/rag_portfolio" in resolved_url
    assert "sslmode=disable" in resolved_url
