from fastapi import APIRouter, Depends, HTTPException, status

from app.config import Settings
from app.db.database import DatabaseManager
from app.dependencies import (
    get_app_settings,
    get_db_manager,
    get_rag_service,
    get_storage_service,
    verify_admin_token,
)
from app.schemas import HealthResponse
from app.services.rag_service import RAGService
from app.services.storage import StorageService

router = APIRouter(tags=["Health"], dependencies=[Depends(verify_admin_token)])


@router.get("/health", response_model=HealthResponse)
def health_check(
    settings: Settings = Depends(get_app_settings),
    db_manager: DatabaseManager = Depends(get_db_manager),
    rag_service: RAGService = Depends(get_rag_service),
    storage_service: StorageService = Depends(get_storage_service),
) -> HealthResponse:
    """Verifica el estado del servicio, la conexión a PostgreSQL y el estado de Chroma."""
    db_ok = db_manager.check_connection()
    chunks = rag_service.get_chunk_count()

    if not db_ok:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="PostgreSQL database is unavailable.",
        )

    return HealthResponse(
        status="ok",
        database="connected",
        vector_store_chunks=chunks,
        storage_backend=storage_service.backend_name,
        gemini_model=settings.gemini_model,
    )
