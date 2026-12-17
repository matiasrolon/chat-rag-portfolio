import logging

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status

from app.config import Settings
from app.dependencies import (
    get_app_settings,
    get_rag_service,
    get_storage_service,
    verify_admin_token,
)
from app.schemas import (
    AddResourceResponse,
    DeleteResourceResponse,
    IndexResponse,
    ResourceItem,
    ResourceListResponse,
    ResourceType,
)
from app.services.rag_service import RAGService
from app.services.storage import StorageService

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Admin"], dependencies=[Depends(verify_admin_token)])


@router.post("/index", response_model=IndexResponse)
def reindex_knowledge_base(
    rag_service: RAGService = Depends(get_rag_service),
) -> IndexResponse:
    """
    Endpoint solo para administrador: descarga todos los archivos originales desde
    Google Cloud Storage, reconstruye la base vectorial Chroma desde cero y
    sincroniza el snapshot nuevamente en GCS.
    """
    logger.info("Solicitud de reindexación completa (/index) recibida.")
    try:
        result = rag_service.reindex_all()
    except Exception as exc:
        logger.exception("Error al ejecutar la reindexación completa: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al reindexar los documentos: {exc}",
        ) from exc

    return IndexResponse(
        status="indexed",
        files_processed=result.files_processed,
        chunks_indexed=result.chunks_indexed,
        processed_files=result.processed_files,
        skipped_files=result.skipped_files,
        synced_to_storage=result.synced_to_storage,
    )


@router.post(
    "/add-resource",
    response_model=AddResourceResponse,
    status_code=status.HTTP_201_CREATED,
)
async def add_resource(
    file: UploadFile = File(..., description="Archivo fuente a subir e indexar."),
    resource_type: ResourceType = Form(
        ...,
        description="Tipo de recurso: pdf, txt, csv o html.",
    ),
    description: str | None = Form(
        default=None,
        max_length=300,
        description="Descripción contextual opcional del recurso (se añade a la cabecera de cada chunk).",
    ),
    settings: Settings = Depends(get_app_settings),
    rag_service: RAGService = Depends(get_rag_service),
) -> AddResourceResponse:
    """
    Endpoint solo para administrador: sube un nuevo recurso (PDF, TXT, CSV o HTML) a
    Google Cloud Storage e indexa sus chunks en la base vectorial Chroma.
    """
    content = await file.read()
    if not content:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="El archivo subido está vacío.",
        )

    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=(
                f"El archivo supera el tamaño máximo permitido de "
                f"{settings.max_upload_size_mb} MB."
            ),
        )

    filename = file.filename or f"resource.{resource_type.value}"
    logger.info(
        "Solicitud /add-resource recibida | filename=%s | type=%s | size_bytes=%d",
        filename,
        resource_type.value,
        len(content),
    )

    try:
        result = rag_service.add_resource(
            filename=filename,
            content=content,
            resource_type=resource_type,
            description=description,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Error al agregar el recurso %s: %s", filename, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al procesar e indexar el recurso: {exc}",
        ) from exc

    return AddResourceResponse(
        status="added",
        filename=result.filename,
        resource_type=result.resource_type,
        description=result.description,
        storage_uri=result.storage_uri,
        updated_at=result.updated_at,
        chunks_added=result.chunks_added,
        synced_to_storage=result.synced_to_storage,
    )


@router.get("/resources", response_model=ResourceListResponse)
def list_resources(
    storage_service: StorageService = Depends(get_storage_service),
) -> ResourceListResponse:
    """Endpoint auxiliar para administrador: lista los archivos originales guardados en el storage."""
    items = storage_service.list_resources()
    return ResourceListResponse(
        storage_backend=storage_service.backend_name,
        total=len(items),
        resources=[
            ResourceItem(
                name=item.name,
                storage_uri=item.uri,
                resource_type=item.resource_type.value if item.resource_type else None,
                description=item.description,
                size_bytes=item.size_bytes,
                updated_at=item.updated_at,
            )
            for item in items
        ],
    )


@router.delete("/resources/{filename}", response_model=DeleteResourceResponse)
def delete_resource(
    filename: str,
    rag_service: RAGService = Depends(get_rag_service),
) -> DeleteResourceResponse:
    """
    Endpoint solo para administrador: elimina un archivo del bucket (GCS o local),
    borra sus chunks asociados de Chroma y sincroniza el snapshot.
    """
    logger.info("Solicitud DELETE /resources/%s recibida.", filename)
    try:
        result = rag_service.delete_resource(filename)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except FileNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        logger.exception("Error al eliminar el recurso %s: %s", filename, exc)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Error al eliminar el recurso: {exc}",
        ) from exc

    return DeleteResourceResponse(
        status="deleted",
        filename=result.filename,
        deleted_from_storage=result.deleted_from_storage,
        chunks_deleted=result.chunks_deleted,
        synced_to_storage=result.synced_to_storage,
    )
