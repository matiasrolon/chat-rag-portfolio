from datetime import datetime
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class ResourceType(str, Enum):
    """Tipos de archivos soportados para ingesta en el RAG."""

    PDF = "pdf"
    TXT = "txt"
    CSV = "csv"
    HTML = "html"


class ChatMessage(BaseModel):
    """Mensaje individual dentro del historial de conversación."""

    role: Literal["user", "assistant"]
    content: str = Field(..., min_length=1, max_length=2000)


class ChatRequest(BaseModel):
    """Cuerpo de la petición al endpoint /chat."""

    question: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="Pregunta sobre la experiencia laboral, proyectos o perfil profesional.",
    )
    history: list[ChatMessage] = Field(
        default_factory=list,
        max_length=40,
        description="Historial breve opcional de mensajes previos de la conversación.",
    )


class SourceChunk(BaseModel):
    """Fragmento de documento utilizado como contexto para responder."""

    source: str
    resource_type: str
    snippet: str


class QuotaUsage(BaseModel):
    """Estado actual de consumo de requests y tokens para la IP del cliente."""

    requests_used: int
    requests_limit: int
    tokens_used: int
    tokens_limit: int
    window_hours: int


class TokenUsage(BaseModel):
    """Detalle de tokens consumidos en una consulta al modelo."""

    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class ChatResponse(BaseModel):
    """Respuesta del endpoint /chat."""

    answer: str
    sources: list[SourceChunk]
    token_usage: TokenUsage
    quota: QuotaUsage


class IndexResponse(BaseModel):
    """Respuesta del endpoint /index tras reindexar todo el conocimiento."""

    status: str
    files_processed: int
    chunks_indexed: int
    processed_files: list[str]
    skipped_files: list[str]
    synced_to_storage: bool


class AddResourceResponse(BaseModel):
    """Respuesta del endpoint /add-resource al subir e indexar un archivo."""

    status: str
    filename: str
    resource_type: ResourceType
    description: str | None = None
    storage_uri: str
    updated_at: datetime | None = None
    chunks_added: int
    synced_to_storage: bool


class ResourceItem(BaseModel):
    """Metadatos de un recurso original almacenado en el storage."""

    name: str
    storage_uri: str
    resource_type: str | None
    description: str | None = None
    size_bytes: int | None = None
    updated_at: datetime | None = None


class ResourceListResponse(BaseModel):
    """Listado de recursos almacenados en GCS o en el storage local."""

    storage_backend: str
    total: int
    resources: list[ResourceItem]


class DeleteResourceResponse(BaseModel):
    """Respuesta del endpoint DELETE /resources/{filename}."""

    status: str
    filename: str
    deleted_from_storage: bool
    chunks_deleted: int
    synced_to_storage: bool


class HealthResponse(BaseModel):
    """Respuesta del endpoint de estado /health."""

    status: str
    database: str
    vector_store_chunks: int
    storage_backend: str
    gemini_model: str
