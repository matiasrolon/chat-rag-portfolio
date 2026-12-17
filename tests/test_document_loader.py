from pathlib import Path

from app.schemas import ResourceType
from app.services.document_loader import load_documents_from_file, split_documents


def test_load_and_split_txt(tmp_path: Path) -> None:
    """Verifica la carga y división en chunks de un archivo TXT."""
    txt_file = tmp_path / "experience.txt"
    txt_file.write_text(
        "Trabajé como Senior Backend Engineer en Acme Corp desarrollando APIs con FastAPI y GCP. " * 10,
        encoding="utf-8",
    )

    docs = load_documents_from_file(
        file_path=txt_file,
        resource_type=ResourceType.TXT,
        source_name="experience.txt",
        storage_uri="gs://bucket/resources/experience.txt",
    )
    assert len(docs) == 1
    assert docs[0].metadata["source"] == "experience.txt"
    assert docs[0].metadata["resource_type"] == "txt"

    chunks = split_documents(docs, chunk_size=200, chunk_overlap=40)
    assert len(chunks) >= 2
    assert all(len(chunk.page_content) <= 200 for chunk in chunks)
    assert all(chunk.page_content.startswith("description: experience.txt") for chunk in chunks)


def test_split_documents_injects_linkedin_filename_and_description(tmp_path: Path) -> None:
    """Verifica que cada fila del CSV reciba la cabecera description con el nombre del archivo."""
    csv_file = tmp_path / "linkedin_recommendations_received.csv"
    csv_file.write_text(
        "First Name,Company,Text\n"
        "Juan,Acme,Excelente ingeniero backend con foco en calidad.\n",
        encoding="utf-8",
    )

    docs = load_documents_from_file(
        file_path=csv_file,
        resource_type=ResourceType.CSV,
        source_name="linkedin_recommendations_received.csv",
        storage_uri="gs://bucket/resources/linkedin_recommendations_received.csv",
        description="Recomendaciones laborales recibidas en LinkedIn",
    )
    chunks = split_documents(docs, chunk_size=500, chunk_overlap=50)
    assert len(chunks) == 1
    content = chunks[0].page_content
    assert "description: linkedin_recommendations_received.csv (linkedin recommendations received)" in content
    assert "Recomendaciones laborales recibidas en LinkedIn" in content
    assert "Excelente ingeniero backend" in content


def test_load_csv(tmp_path: Path) -> None:
    """Verifica la carga fila por fila de un archivo CSV."""
    csv_file = tmp_path / "projects.csv"
    csv_file.write_text(
        "project,technologies,year\n"
        "Portfolio RAG,FastAPI;LangChain;Chroma;GCP,2026\n"
        "Ecommerce API,Python;MySQL;Docker,2025\n",
        encoding="utf-8",
    )

    docs = load_documents_from_file(
        file_path=csv_file,
        resource_type=ResourceType.CSV,
        source_name="projects.csv",
        storage_uri="gs://bucket/resources/projects.csv",
    )
    assert len(docs) == 2
    assert "Portfolio RAG" in docs[0].page_content
    assert docs[0].metadata["resource_type"] == "csv"


def test_load_html(tmp_path: Path) -> None:
    """Verifica la extracción de texto limpio desde un archivo HTML."""
    html_file = tmp_path / "about.html"
    html_file.write_text(
        "<html><head><title>Sobre mí</title></head>"
        "<body><h1>Experiencia</h1><p>Arquitectura cloud en Google Cloud Run.</p></body></html>",
        encoding="utf-8",
    )

    docs = load_documents_from_file(
        file_path=html_file,
        resource_type=ResourceType.HTML,
        source_name="about.html",
        storage_uri="gs://bucket/resources/about.html",
    )
    assert len(docs) == 1
    assert "Google Cloud Run" in docs[0].page_content
    assert docs[0].metadata["resource_type"] == "html"


def test_load_pdf(tmp_path: Path) -> None:
    """Verifica la extracción de texto desde un archivo PDF válido mínimo."""
    # PDF mínimo de 1 página con el texto legible "Experiencia en FastAPI y GCP"
    pdf_bytes = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >> endobj\n"
        b"4 0 obj << /Length 59 >> stream\n"
        b"BT /F1 12 Tf 20 80 Td (Experiencia en FastAPI y GCP) Tj ET\n"
        b"endstream endobj\n"
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
        b"xref\n0 6\n"
        b"0000000000 65535 f \n"
        b"0000000009 00000 n \n"
        b"0000000058 00000 n \n"
        b"0000000115 00000 n \n"
        b"0000000241 00000 n \n"
        b"0000000350 00000 n \n"
        b"trailer << /Size 6 /Root 1 0 R >>\n"
        b"startxref\n420\n%%EOF\n"
    )
    pdf_file = tmp_path / "cv.pdf"
    pdf_file.write_bytes(pdf_bytes)

    docs = load_documents_from_file(
        file_path=pdf_file,
        resource_type=ResourceType.PDF,
        source_name="cv.pdf",
        storage_uri="gs://bucket/resources/cv.pdf",
    )
    assert len(docs) == 1
    assert "FastAPI" in docs[0].page_content
    assert docs[0].metadata["resource_type"] == "pdf"
