import json
import logging
import re
import shutil
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from google.api_core.exceptions import NotFound
from google.cloud import storage

from app.config import Settings
from app.schemas import ResourceType

logger = logging.getLogger(__name__)

# Mapeo de extensiones de archivo a tipos de recurso soportados
EXTENSION_TO_RESOURCE_TYPE: dict[str, ResourceType] = {
    ".pdf": ResourceType.PDF,
    ".txt": ResourceType.TXT,
    ".csv": ResourceType.CSV,
    ".html": ResourceType.HTML,
    ".htm": ResourceType.HTML,
}

# Tipos MIME asignados al subir archivos a Google Cloud Storage
RESOURCE_TYPE_TO_CONTENT_TYPE: dict[ResourceType, str] = {
    ResourceType.PDF: "application/pdf",
    ResourceType.TXT: "text/plain; charset=utf-8",
    ResourceType.CSV: "text/csv; charset=utf-8",
    ResourceType.HTML: "text/html; charset=utf-8",
}


def _utcnow() -> datetime:
    """Devuelve la fecha y hora actual en UTC con zona horaria."""
    return datetime.now(timezone.utc)


def _parse_iso_datetime(value: str | None) -> datetime | None:
    """Convierte una cadena ISO 8601 a datetime en UTC, o devuelve None si es inválida."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except ValueError:
        return None


@dataclass
class StoredResource:
    """Representa un archivo original guardado en el backend de almacenamiento."""

    name: str
    key: str
    uri: str
    resource_type: ResourceType | None
    size_bytes: int | None = None
    description: str | None = None
    updated_at: datetime | None = None


def infer_resource_type(filename: str) -> ResourceType | None:
    """Infiere el tipo de recurso a partir de la extensión del archivo."""
    suffix = Path(filename).suffix.lower()
    return EXTENSION_TO_RESOURCE_TYPE.get(suffix)


def sanitize_filename(filename: str, resource_type: ResourceType) -> str:
    """Limpia el nombre de archivo para evitar path traversal y asegura la extensión correcta."""
    base = Path(filename or "resource").name
    cleaned = re.sub(r"[^a-zA-Z0-9._-]+", "_", base).strip("._")
    if not cleaned:
        cleaned = "resource"

    inferred = infer_resource_type(cleaned)
    if inferred != resource_type:
        stem = Path(cleaned).stem or "resource"
        cleaned = f"{stem}.{resource_type.value}"
    return cleaned


def validate_filename_matches_type(filename: str, resource_type: ResourceType) -> None:
    """Valida que la extensión explícita del archivo coincida con el resource_type elegido."""
    suffix = Path(filename or "").suffix.lower()
    if not suffix:
        return

    expected_extensions = {
        ResourceType.PDF: {".pdf"},
        ResourceType.TXT: {".txt"},
        ResourceType.CSV: {".csv"},
        ResourceType.HTML: {".html", ".htm"},
    }
    if suffix not in expected_extensions[resource_type]:
        allowed = ", ".join(sorted(expected_extensions[resource_type]))
        raise ValueError(
            f"La extensión del archivo '{suffix}' no coincide con resource_type='{resource_type.value}' "
            f"(se esperaba: {allowed})."
        )


def validate_resource_name(filename: str) -> str:
    """Valida el nombre de un recurso recibido por ruta para evitar path traversal."""
    cleaned = filename.strip()
    if not cleaned or "/" in cleaned or "\\" in cleaned or cleaned in {".", ".."}:
        raise ValueError("Nombre de archivo inválido.")
    return cleaned


class StorageService(ABC):
    """Interfaz abstracta de almacenamiento para archivos fuente del RAG y snapshots de Chroma."""

    @property
    @abstractmethod
    def backend_name(self) -> str: ...

    @abstractmethod
    def get_resource_uri(self, filename: str) -> str: ...

    @abstractmethod
    def upload_resource(
        self,
        filename: str,
        content: bytes,
        resource_type: ResourceType,
        description: str | None = None,
    ) -> StoredResource: ...

    @abstractmethod
    def delete_resource(self, filename: str) -> bool: ...

    @abstractmethod
    def list_resources(self) -> list[StoredResource]: ...

    @abstractmethod
    def download_resource(self, key: str, destination_path: Path) -> Path: ...

    @abstractmethod
    def upload_chroma_snapshot(self, archive_path: Path) -> str: ...

    @abstractmethod
    def download_chroma_snapshot(self, destination_path: Path) -> bool: ...


class GCSStorageService(StorageService):
    """Backend de Google Cloud Storage utilizando Application Default Credentials (ADC)."""

    def __init__(self, settings: Settings) -> None:
        self.bucket_name = settings.gcs_bucket_name.strip()
        self.resources_prefix = settings.gcs_resources_prefix.strip().strip("/")
        self.snapshot_blob_name = settings.gcs_chroma_snapshot_blob.strip().lstrip("/")
        self._client: storage.Client | None = None

    @property
    def backend_name(self) -> str:
        return "gcs"

    @property
    def client(self) -> storage.Client:
        if self._client is None:
            self._client = storage.Client()
        return self._client

    @property
    def bucket(self) -> storage.Bucket:
        if not self.bucket_name:
            raise ValueError(
                "GCS_BUCKET_NAME debe estar configurado cuando STORAGE_BACKEND=gcs."
            )
        return self.client.bucket(self.bucket_name)

    def _resource_key(self, filename: str) -> str:
        if self.resources_prefix:
            return f"{self.resources_prefix}/{filename}"
        return filename

    def get_resource_uri(self, filename: str) -> str:
        """Devuelve la URI esperada en GCS para un nombre de archivo ya saneado."""
        bucket_name = self.bucket.name
        key = self._resource_key(filename)
        return f"gs://{bucket_name}/{key}"

    def upload_resource(
        self,
        filename: str,
        content: bytes,
        resource_type: ResourceType,
        description: str | None = None,
    ) -> StoredResource:
        """Sube el archivo original a GCS y persiste tipo, descripción y fecha de actualización en metadatos."""
        safe_name = sanitize_filename(filename, resource_type)
        key = self._resource_key(safe_name)
        now = _utcnow()
        clean_description = description.strip() if description and description.strip() else None

        metadata: dict[str, str] = {
            "resource_type": resource_type.value,
            "updated_at": now.isoformat(),
        }
        if clean_description:
            metadata["description"] = clean_description

        blob = self.bucket.blob(key)
        blob.metadata = metadata
        blob.upload_from_string(
            content,
            content_type=RESOURCE_TYPE_TO_CONTENT_TYPE[resource_type],
        )
        # Preferir el timestamp oficial asignado por GCS si está disponible tras la subida
        updated_at = blob.updated.astimezone(timezone.utc) if blob.updated else now
        uri = f"gs://{self.bucket_name}/{key}"
        logger.info("Recurso subido a GCS: %s (%d bytes)", uri, len(content))
        return StoredResource(
            name=safe_name,
            key=key,
            uri=uri,
            resource_type=resource_type,
            size_bytes=len(content),
            description=clean_description,
            updated_at=updated_at,
        )

    def delete_resource(self, filename: str) -> bool:
        """Elimina un archivo del bucket de GCS y devuelve True si existía."""
        safe_name = validate_resource_name(filename)
        key = self._resource_key(safe_name)
        blob = self.bucket.blob(key)
        try:
            if not blob.exists():
                return False
            blob.delete()
            logger.info("Recurso eliminado de GCS: gs://%s/%s", self.bucket_name, key)
            return True
        except NotFound:
            return False

    def list_resources(self) -> list[StoredResource]:
        """Lista todos los archivos almacenados bajo el prefijo de recursos con sus metadatos y fecha."""
        bucket_name = self.bucket.name
        prefix = f"{self.resources_prefix}/" if self.resources_prefix else None
        blobs = self.client.list_blobs(bucket_name, prefix=prefix)
        items: list[StoredResource] = []
        for blob in blobs:
            if blob.name.endswith("/"):
                continue
            name = Path(blob.name).name
            custom_metadata = blob.metadata or {}
            meta_type = custom_metadata.get("resource_type")
            resource_type: ResourceType | None = None
            if meta_type:
                try:
                    resource_type = ResourceType(meta_type.lower())
                except ValueError:
                    resource_type = None
            if resource_type is None:
                resource_type = infer_resource_type(name)

            description = (custom_metadata.get("description") or "").strip() or None
            # Usar el timestamp nativo de GCS (blob.updated) y, si no estuviera, el de metadatos
            if blob.updated is not None:
                updated_at = blob.updated.astimezone(timezone.utc)
            else:
                updated_at = _parse_iso_datetime(custom_metadata.get("updated_at"))

            items.append(
                StoredResource(
                    name=name,
                    key=blob.name,
                    uri=f"gs://{self.bucket_name}/{blob.name}",
                    resource_type=resource_type,
                    size_bytes=blob.size,
                    description=description,
                    updated_at=updated_at,
                )
            )
        return items

    def download_resource(self, key: str, destination_path: Path) -> Path:
        """Descarga un recurso específico desde GCS hacia una ruta local temporal."""
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        blob = self.bucket.blob(key)
        blob.download_to_filename(str(destination_path))
        return destination_path

    def upload_chroma_snapshot(self, archive_path: Path) -> str:
        """Sube el archivo comprimido con la base vectorial Chroma a GCS."""
        blob = self.bucket.blob(self.snapshot_blob_name)
        blob.upload_from_filename(str(archive_path), content_type="application/gzip")
        uri = f"gs://{self.bucket_name}/{self.snapshot_blob_name}"
        logger.info("Snapshot de Chroma sincronizado en %s", uri)
        return uri

    def download_chroma_snapshot(self, destination_path: Path) -> bool:
        """Descarga el último snapshot de Chroma desde GCS si existe."""
        blob = self.bucket.blob(self.snapshot_blob_name)
        try:
            if not blob.exists():
                return False
            destination_path.parent.mkdir(parents=True, exist_ok=True)
            blob.download_to_filename(str(destination_path))
            logger.info(
                "Snapshot de Chroma descargado desde gs://%s/%s",
                self.bucket_name,
                self.snapshot_blob_name,
            )
            return True
        except NotFound:
            return False


class LocalStorageService(StorageService):
    """Backend de almacenamiento en disco local para desarrollo sin conexión y tests."""

    def __init__(self, settings: Settings) -> None:
        self.base_dir = Path(settings.local_storage_dir).resolve()
        self.resources_dir = self.base_dir / (
            settings.gcs_resources_prefix.strip().strip("/") or "resources"
        )
        self.metadata_dir = self.base_dir / ".resource_metadata"
        self.snapshot_path = self.base_dir / settings.gcs_chroma_snapshot_blob.lstrip("/")
        self.resources_dir.mkdir(parents=True, exist_ok=True)
        self.metadata_dir.mkdir(parents=True, exist_ok=True)
        self.snapshot_path.parent.mkdir(parents=True, exist_ok=True)

    @property
    def backend_name(self) -> str:
        return "local"

    def get_resource_uri(self, filename: str) -> str:
        """Devuelve la URI local esperada para un nombre de archivo ya saneado."""
        return (self.resources_dir / filename).as_uri()

    def _metadata_path(self, key: str) -> Path:
        safe_meta_key = key.replace("/", "__")
        return self.metadata_dir / f"{safe_meta_key}.json"

    def _write_local_metadata(
        self,
        key: str,
        resource_type: ResourceType,
        description: str | None,
        updated_at: datetime,
    ) -> None:
        meta_path = self._metadata_path(key)
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "resource_type": resource_type.value,
            "description": description,
            "updated_at": updated_at.isoformat(),
        }
        meta_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    def _read_local_metadata(self, key: str) -> dict[str, str | None]:
        meta_path = self._metadata_path(key)
        if not meta_path.exists():
            return {}
        try:
            data = json.loads(meta_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def upload_resource(
        self,
        filename: str,
        content: bytes,
        resource_type: ResourceType,
        description: str | None = None,
    ) -> StoredResource:
        """Guarda el archivo original y sus metadatos en el almacenamiento local."""
        safe_name = sanitize_filename(filename, resource_type)
        clean_description = description.strip() if description and description.strip() else None
        now = _utcnow()

        target = self.resources_dir / safe_name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        self._write_local_metadata(
            key=safe_name,
            resource_type=resource_type,
            description=clean_description,
            updated_at=now,
        )
        return StoredResource(
            name=safe_name,
            key=safe_name,
            uri=target.as_uri(),
            resource_type=resource_type,
            size_bytes=len(content),
            description=clean_description,
            updated_at=now,
        )

    def delete_resource(self, filename: str) -> bool:
        """Elimina un archivo del almacenamiento local junto con su archivo de metadatos."""
        safe_name = validate_resource_name(filename)
        target = (self.resources_dir / safe_name).resolve()
        if not str(target).startswith(str(self.resources_dir)):
            raise ValueError("Nombre de archivo inválido.")
        if not target.exists() or not target.is_file():
            return False

        target.unlink()
        meta_path = self._metadata_path(safe_name)
        if meta_path.exists():
            meta_path.unlink()
        logger.info("Recurso eliminado del storage local: %s", target)
        return True

    def list_resources(self) -> list[StoredResource]:
        """Lista todos los archivos presentes en la carpeta local junto con su última modificación."""
        items: list[StoredResource] = []
        if not self.resources_dir.exists():
            return items
        for path in sorted(self.resources_dir.rglob("*")):
            if not path.is_file():
                continue
            rel_key = path.relative_to(self.resources_dir).as_posix()
            meta = self._read_local_metadata(rel_key)

            meta_type = meta.get("resource_type")
            resource_type: ResourceType | None = None
            if isinstance(meta_type, str) and meta_type:
                try:
                    resource_type = ResourceType(meta_type.lower())
                except ValueError:
                    resource_type = None
            if resource_type is None:
                resource_type = infer_resource_type(path.name)

            description_raw = meta.get("description")
            description = (
                description_raw.strip()
                if isinstance(description_raw, str) and description_raw.strip()
                else None
            )
            updated_at = _parse_iso_datetime(
                meta.get("updated_at") if isinstance(meta.get("updated_at"), str) else None
            )
            if updated_at is None:
                updated_at = datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)

            items.append(
                StoredResource(
                    name=path.name,
                    key=rel_key,
                    uri=path.as_uri(),
                    resource_type=resource_type,
                    size_bytes=path.stat().st_size,
                    description=description,
                    updated_at=updated_at,
                )
            )
        return items

    def download_resource(self, key: str, destination_path: Path) -> Path:
        """Copia un recurso local validando que no salga del directorio permitido."""
        source = (self.resources_dir / key).resolve()
        if not str(source).startswith(str(self.resources_dir)):
            raise ValueError("Clave de recurso inválida.")
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination_path)
        return destination_path

    def upload_chroma_snapshot(self, archive_path: Path) -> str:
        """Guarda una copia del snapshot de Chroma en el almacenamiento local."""
        self.snapshot_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(archive_path, self.snapshot_path)
        return self.snapshot_path.as_uri()

    def download_chroma_snapshot(self, destination_path: Path) -> bool:
        """Copia el snapshot de Chroma desde el almacenamiento local si existe."""
        if not self.snapshot_path.exists():
            return False
        destination_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.snapshot_path, destination_path)
        return True


def create_storage_service(settings: Settings) -> StorageService:
    """Devuelve el backend de almacenamiento configurado (GCS o local)."""
    if settings.storage_backend == "local":
        return LocalStorageService(settings)
    return GCSStorageService(settings)
