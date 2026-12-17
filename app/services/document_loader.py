import re
from pathlib import Path

from langchain_community.document_loaders import (
    BSHTMLLoader,
    CSVLoader,
    PyPDFLoader,
    TextLoader,
)
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.schemas import ResourceType


def _normalize_whitespace(text: str) -> str:
    """Normaliza saltos de línea y elimina espacios sobrantes del texto extraído."""
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _humanize_filename(source_name: str) -> str:
    """Convierte un nombre de archivo en texto legible para mejorar la búsqueda semántica."""
    stem = Path(source_name).stem
    readable = re.sub(r"[_-]+", " ", stem).strip()
    return re.sub(r"\s{2,}", " ", readable)


def build_chunk_header(source_name: str, description: str | None = None) -> str:
    """
    Construye la cabecera contextual que se antepone a cada chunk antes de vectorizarlo.

    Incluye siempre el nombre del archivo (y su versión legible) junto con la descripción
    opcional para que tanto Chroma como el LLM conozcan el contexto del recurso.
    """
    readable_name = _humanize_filename(source_name)
    header_parts = [f"description: {source_name}"]
    if readable_name and readable_name.lower() != source_name.lower():
        header_parts[0] = f"description: {source_name} ({readable_name})"

    if description and description.strip():
        header_parts.append(description.strip())

    return " - ".join(header_parts) + "\n"


def load_documents_from_file(
    file_path: Path,
    resource_type: ResourceType,
    source_name: str,
    storage_uri: str,
    description: str | None = None,
) -> list[Document]:
    """Carga un archivo local como documentos de LangChain según su tipo (PDF, TXT, CSV o HTML)."""
    if resource_type == ResourceType.PDF:
        loader = PyPDFLoader(str(file_path))
        docs = loader.load()
    elif resource_type == ResourceType.TXT:
        loader = TextLoader(str(file_path), encoding="utf-8", autodetect_encoding=True)
        docs = loader.load()
    elif resource_type == ResourceType.CSV:
        loader = CSVLoader(file_path=str(file_path), encoding="utf-8")
        docs = loader.load()
    elif resource_type == ResourceType.HTML:
        loader = BSHTMLLoader(
            file_path=str(file_path),
            open_encoding="utf-8",
            bs_kwargs={"features": "html.parser"},
        )
        docs = loader.load()
    else:
        raise ValueError(f"Tipo de recurso no soportado: {resource_type}")

    clean_description = description.strip() if description and description.strip() else None
    cleaned_docs: list[Document] = []
    for index, doc in enumerate(docs):
        content = _normalize_whitespace(doc.page_content or "")
        if not content:
            continue
        metadata: dict[str, str | int] = {
            "source": source_name,
            "resource_type": resource_type.value,
            "storage_uri": storage_uri,
        }
        if clean_description:
            metadata["description"] = clean_description
        if "page" in doc.metadata and isinstance(doc.metadata["page"], int):
            metadata["page"] = doc.metadata["page"]
        if "row" in doc.metadata and isinstance(doc.metadata["row"], int):
            metadata["row"] = doc.metadata["row"]
        if "title" in doc.metadata and isinstance(doc.metadata["title"], str):
            metadata["title"] = doc.metadata["title"]
        metadata["doc_index"] = index

        cleaned_docs.append(Document(page_content=content, metadata=metadata))

    return cleaned_docs


def split_documents(
    documents: list[Document],
    chunk_size: int,
    chunk_overlap: int,
) -> list[Document]:
    """
    Divide los documentos cargados en chunks con solapamiento configurable e inyecta
    una cabecera 'description' con el nombre del archivo en cada chunk resultante.
    """
    if not documents:
        return []

    enriched_chunks: list[Document] = []
    for doc in documents:
        source_name = str(doc.metadata.get("source", "resource"))
        description_meta = doc.metadata.get("description")
        description = description_meta if isinstance(description_meta, str) else None
        header = build_chunk_header(source_name=source_name, description=description)

        # Reservar el espacio de la cabecera para que cada chunk respete chunk_size
        effective_chunk_size = max(50, chunk_size - len(header))
        effective_overlap = min(chunk_overlap, max(0, effective_chunk_size - 1))

        splitter = RecursiveCharacterTextSplitter(
            chunk_size=effective_chunk_size,
            chunk_overlap=effective_overlap,
            separators=["\n\n", "\n", ". ", " ", ""],
        )
        split_parts = splitter.split_documents([doc])
        for chunk in split_parts:
            body = chunk.page_content.strip()
            if not body:
                continue
            enriched_chunks.append(
                Document(
                    page_content=f"{header}{body}",
                    metadata=dict(chunk.metadata),
                )
            )

    return enriched_chunks
