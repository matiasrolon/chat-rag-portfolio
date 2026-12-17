from logging.config import fileConfig

from alembic import context
from sqlalchemy.engine import Connection

# Importar configuración y modelos para que Base.metadata incluya todas las tablas
from app.config import Settings
from app.db.database import create_db_engine
from app.db.models import Base

config = context.config

# Configurar el logging de Alembic si se ejecutó desde CLI con alembic.ini
if config.config_file_name is not None and not config.attributes.get("skip_logging_config"):
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _resolve_settings() -> Settings:
    """Obtiene la configuración desde los atributos de Alembic o desde .env."""
    custom_settings = config.attributes.get("settings")
    if isinstance(custom_settings, Settings):
        return custom_settings

    configured_url = (config.get_main_option("sqlalchemy.url") or "").strip()
    if configured_url:
        return Settings(database_url=configured_url)

    return Settings()


def _run_migrations_with_connection(connection: Connection) -> None:
    """Configura el contexto de Alembic sobre una conexión activa y ejecuta las migraciones."""
    is_sqlite = connection.dialect.name == "sqlite"
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        render_as_batch=is_sqlite,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline() -> None:
    """Ejecuta migraciones en modo offline (genera SQL sin conectarse a la base de datos)."""
    settings = _resolve_settings()
    db_url = str(settings.build_database_url())

    context.configure(
        url=db_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Ejecuta migraciones en modo online reutilizando una conexión existente o creando el engine."""
    existing_connection = config.attributes.get("connection")
    if existing_connection is not None:
        _run_migrations_with_connection(existing_connection)
        return

    settings = _resolve_settings()
    connectable = create_db_engine(settings)

    try:
        with connectable.connect() as connection:
            _run_migrations_with_connection(connection)
    finally:
        connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
