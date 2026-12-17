from pathlib import Path

from alembic import command
from sqlalchemy import inspect

from app.config import Settings
from app.db.database import create_db_engine
from app.db.migrations import build_alembic_config, run_migrations_to_head


def test_alembic_upgrade_downgrade_and_check_drift(tmp_path: Path) -> None:
    """Verifica upgrade head, detección de drift con modelos y downgrade base en Alembic."""
    settings = Settings(_env_file=None, database_url=f"sqlite:///{tmp_path / 'migrations.db'}")
    engine = create_db_engine(settings)

    try:
        # 1. Aplicar migraciones hasta head
        run_migrations_to_head(engine, settings)

        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert "ip_rate_limits" in tables
        assert "chat_audit_logs" in tables
        assert "alembic_version" in tables

        # 2. Verificar que los modelos en app/db/models.py coincidan sin diferencias con la migración
        alembic_cfg = build_alembic_config(settings)
        with engine.connect() as connection:
            alembic_cfg.attributes["connection"] = connection
            command.check(alembic_cfg)

        # 3. Revertir a base y confirmar que las tablas se eliminan limpiamente
        with engine.begin() as connection:
            alembic_cfg.attributes["connection"] = connection
            command.downgrade(alembic_cfg, "base")

        inspector_after = inspect(engine)
        tables_after = set(inspector_after.get_table_names())
        assert "ip_rate_limits" not in tables_after
        assert "chat_audit_logs" not in tables_after
    finally:
        engine.dispose()
