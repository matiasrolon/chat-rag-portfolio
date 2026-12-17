import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy.engine import Engine

from app.config import Settings

logger = logging.getLogger(__name__)

# Directorio raíz del repositorio donde se ubican alembic.ini y la carpeta alembic/
PROJECT_ROOT = Path(__file__).resolve().parents[2]


def build_alembic_config(settings: Settings | None = None) -> Config:
    """Construye una configuración de Alembic independiente del directorio de trabajo actual."""
    alembic_ini_path = PROJECT_ROOT / "alembic.ini"
    alembic_scripts_path = PROJECT_ROOT / "alembic"

    alembic_cfg = Config(str(alembic_ini_path))
    alembic_cfg.set_main_option("script_location", str(alembic_scripts_path))
    alembic_cfg.attributes["skip_logging_config"] = True
    if settings is not None:
        alembic_cfg.attributes["settings"] = settings
    return alembic_cfg


def run_migrations_to_head(engine: Engine, settings: Settings | None = None) -> None:
    """Aplica todas las migraciones pendientes de Alembic hasta la revisión 'head'."""
    alembic_cfg = build_alembic_config(settings)
    with engine.begin() as connection:
        alembic_cfg.attributes["connection"] = connection
        command.upgrade(alembic_cfg, "head")
    logger.info("Migraciones de Alembic aplicadas correctamente hasta 'head'.")
