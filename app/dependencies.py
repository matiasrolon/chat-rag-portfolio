import hmac
import logging
from collections.abc import Generator

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.database import DatabaseManager
from app.logging_config import mask_secret
from app.services.rag_service import RAGService
from app.services.rate_limiter import RateLimiterService
from app.services.storage import StorageService

logger = logging.getLogger(__name__)
bearer_scheme = HTTPBearer(auto_error=False)


def get_app_settings(request: Request) -> Settings:
    """Obtiene la configuración actual desde el estado de la aplicación."""
    return request.app.state.settings


def get_db_manager(request: Request) -> DatabaseManager:
    """Obtiene el administrador de base de datos."""
    return request.app.state.db_manager


def get_db(
    db_manager: DatabaseManager = Depends(get_db_manager),
) -> Generator[Session, None, None]:
    """Provee una sesión de SQLAlchemy por petición y la cierra al finalizar."""
    yield from db_manager.get_session()


def get_rate_limiter(request: Request) -> RateLimiterService:
    """Obtiene el servicio de control de límites por IP."""
    return request.app.state.rate_limiter


def get_storage_service(request: Request) -> StorageService:
    """Obtiene el servicio de almacenamiento (GCS o local)."""
    return request.app.state.storage_service


def get_rag_service(request: Request) -> RAGService:
    """Obtiene el servicio principal de RAG y Chroma."""
    return request.app.state.rag_service


def get_client_ip(
    request: Request,
    settings: Settings = Depends(get_app_settings),
) -> str:
    """
    Extrae de forma segura la IP real del cliente detrás del proxy de Google Cloud Run.

    Cloud Run agrega la IP real del cliente al final de X-Forwarded-For. Leer desde la
    derecha según TRUSTED_PROXY_COUNT evita que un bot falsifique el primer valor de la
    cabecera para evadir el límite por IP.
    """
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for and settings.trusted_proxy_count > 0:
        ip_list = [ip.strip() for ip in forwarded_for.split(",") if ip.strip()]
        if ip_list:
            index = max(0, len(ip_list) - settings.trusted_proxy_count)
            return ip_list[index][:64]

    if request.client and request.client.host:
        return request.client.host[:64]

    return "unknown"


def verify_admin_token(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    settings: Settings = Depends(get_app_settings),
) -> None:
    """Valida el Bearer token contra ADMIN_API_TOKEN usando comparación en tiempo constante."""
    expected_token = settings.admin_api_token.strip()
    if not expected_token:
        logger.error(
            "Acceso admin rechazado en %s: ADMIN_API_TOKEN está vacío en el servidor.",
            request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="ADMIN_API_TOKEN no está configurado en el servidor.",
        )

    if credentials is None or credentials.scheme.lower() != "bearer":
        logger.warning(
            "Acceso admin rechazado en %s: cabecera Authorization faltante o esquema inválido (scheme=%s).",
            request.url.path,
            credentials.scheme if credentials else None,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Se requiere autenticación de administrador (Authorization: Bearer <token>).",
            headers={"WWW-Authenticate": "Bearer"},
        )

    received_token = credentials.credentials.strip()
    if not hmac.compare_digest(received_token, expected_token):
        # Diagnóstico seguro sin exponer los tokens completos en los logs
        has_duplicate_bearer = received_token.lower().startswith("bearer ")
        logger.warning(
            "Token de administrador inválido en %s | recibido=%s | esperado=%s | prefijo_bearer_duplicado=%s",
            request.url.path,
            mask_secret(received_token),
            mask_secret(expected_token),
            has_duplicate_bearer,
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token de administrador inválido.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    logger.debug("Token de administrador validado correctamente en %s.", request.url.path)
