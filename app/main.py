import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import BaseChatModel

from app.config import Settings, get_settings
from app.db.database import DatabaseManager
from app.db.migrations import run_migrations_to_head
from app.logging_config import RequestLoggingMiddleware, configure_logging
from app.routers import admin, chat, health
from app.services.rag_service import RAGService
from app.services.rate_limiter import RateLimiterService
from app.services.storage import StorageService, create_storage_service

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    storage_service: StorageService | None = None,
    llm: BaseChatModel | None = None,
    embeddings: Embeddings | None = None,
) -> FastAPI:
    """Fábrica de la aplicación FastAPI preparada para entorno local y Google Cloud Run."""
    app_settings = settings or get_settings()
    configure_logging(app_settings.log_level)

    db_manager = DatabaseManager(app_settings)
    rate_limiter = RateLimiterService(app_settings)
    resolved_storage = storage_service or create_storage_service(app_settings)
    rag_service = RAGService(
        settings=app_settings,
        storage_service=resolved_storage,
        llm=llm,
        embeddings=embeddings,
    )

    @asynccontextmanager
    async def lifespan(fastapi_app: FastAPI):
        # Al iniciar, se aplican migraciones de Alembic (si está habilitado) y se restaura Chroma
        logger.info(
            "Iniciando %s | log_level=%s | storage=%s | model=%s | admin_token_configurado=%s",
            app_settings.app_name,
            app_settings.log_level,
            app_settings.storage_backend,
            app_settings.gemini_model,
            bool(app_settings.admin_api_token.strip()),
        )
        if app_settings.run_migrations_on_startup:
            run_migrations_to_head(db_manager.engine, app_settings)
        rag_service.initialize()
        yield
        # Al cerrar, se liberan las conexiones del pool de base de datos
        logger.info("Cerrando conexiones de la aplicación.")
        db_manager.dispose()

    fastapi_app = FastAPI(
        title=app_settings.app_name,
        description=(
            "API FastAPI con arquitectura RAG (LangChain + Chroma + Google Gemini Flash) "
            "para responder consultas sobre experiencia laboral desde un portfolio en React."
        ),
        version="1.0.0",
        lifespan=lifespan,
    )

    fastapi_app.state.settings = app_settings
    fastapi_app.state.db_manager = db_manager
    fastapi_app.state.rate_limiter = rate_limiter
    fastapi_app.state.storage_service = resolved_storage
    fastapi_app.state.rag_service = rag_service

    # Habilitar CORS para permitir peticiones desde el frontend en React
    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=app_settings.cors_origins_list,
        allow_credentials=True,
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    # Registrar cada petición HTTP con su código de estado y tiempo de respuesta
    fastapi_app.add_middleware(RequestLoggingMiddleware)

    fastapi_app.include_router(health.router)
    fastapi_app.include_router(chat.router)
    fastapi_app.include_router(admin.router)

    return fastapi_app


app = create_app()
