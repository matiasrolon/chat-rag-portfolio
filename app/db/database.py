import logging
from collections.abc import Generator

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import NullPool, StaticPool

from app.config import Settings
from app.db.models import Base

logger = logging.getLogger(__name__)


def create_db_engine(settings: Settings) -> Engine:
    """
    Crea el motor de SQLAlchemy configurado para PostgreSQL (Supabase/local) o SQLite en tests.

    - Con Supabase Transaction Pooler (puerto 6543): desactiva prepared statements en psycopg v3
      y utiliza NullPool para delegar el pooling a Supavisor.
    - Con Supabase Session Pooler (puerto 5432) o Postgres estándar: usa un pool chico con
      pool_pre_ping y pool_recycle corto para tolerar inactividad en Cloud Run.
    """
    db_url = settings.build_database_url()
    url_str = str(db_url)

    if url_str.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
        if ":memory:" in url_str:
            return create_engine(
                db_url,
                connect_args=connect_args,
                poolclass=StaticPool,
            )
        return create_engine(db_url, connect_args=connect_args)

    if settings.is_transaction_pooler():
        # El Transaction Pooler de Supavisor no soporta prepared statements de sesión
        return create_engine(
            db_url,
            connect_args={"prepare_threshold": None},
            poolclass=NullPool,
            future=True,
        )

    # Pool acotado compatible con Supabase Session Pooler (plan gratuito) y Cloud Run
    return create_engine(
        db_url,
        pool_pre_ping=True,
        pool_recycle=300,
        pool_size=3,
        max_overflow=2,
        future=True,
    )


class DatabaseManager:
    """Encapsula el ciclo de vida del motor y las sesiones de base de datos."""

    def __init__(self, settings: Settings) -> None:
        self.engine = create_db_engine(settings)
        self.session_factory = sessionmaker(
            bind=self.engine,
            autocommit=False,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )

    def init_tables(self) -> None:
        """Crea las tablas si aún no existen en la base de datos."""
        Base.metadata.create_all(bind=self.engine)
        logger.info("Tablas de base de datos inicializadas correctamente.")

    def check_connection(self) -> bool:
        """Verifica que la conexión con la base de datos esté activa."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True
        except Exception as exc:
            logger.error("Error al verificar la conexión con la base de datos: %s", exc)
            return False

    def get_session(self) -> Generator[Session, None, None]:
        """Genera una sesión de base de datos y garantiza su cierre al finalizar."""
        db = self.session_factory()
        try:
            yield db
        finally:
            db.close()

    def dispose(self) -> None:
        """Cierra y libera todas las conexiones del pool."""
        self.engine.dispose()
