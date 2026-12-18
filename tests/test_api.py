from pathlib import Path

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.schemas import ResourceType
from app.services.rag_service import RAGService
from app.services.storage import LocalStorageService
from tests.conftest import DeterministicFakeEmbeddings, FakePortfolioChatModel

ADMIN_HEADERS = {"Authorization": "Bearer super-secret-admin-token"}


def test_health_endpoint(client: TestClient) -> None:
    """Verifica que /health requiera token admin y responda con el estado de la DB y el modelo."""
    assert client.get("/health").status_code == 401
    assert (
        client.get("/health", headers={"Authorization": "Bearer wrong-token"}).status_code
        == 401
    )

    response = client.get("/health", headers=ADMIN_HEADERS)
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["database"] == "connected"
    assert body["gemini_model"] == "gemini-2.5-flash-lite"


def test_admin_endpoints_require_valid_token(client: TestClient) -> None:
    """Comprueba que los endpoints de administración rechacen peticiones sin token válido."""
    assert client.post("/index").status_code == 401
    assert (
        client.post("/index", headers={"Authorization": "Bearer wrong-token"}).status_code
        == 401
    )
    assert client.get("/resources").status_code == 401

    response = client.post(
        "/add-resource",
        files={"file": ("cv.txt", b"Experiencia en Python", "text/plain")},
        data={"resource_type": "txt"},
    )
    assert response.status_code == 401


def test_add_resource_reindex_and_chat_flow(client: TestClient) -> None:
    """Valida el flujo completo: subir recursos, listar, reindexar y consultar /chat."""
    # 1. Subir recurso TXT
    add_txt_response = client.post(
        "/add-resource",
        headers=ADMIN_HEADERS,
        files={
            "file": (
                "experience.txt",
                b"Entre 2022 y 2026 trabaje como Backend Lead usando Python, FastAPI y Google Cloud Run.",
                "text/plain",
            )
        },
        data={"resource_type": "txt"},
    )
    assert add_txt_response.status_code == 201
    txt_data = add_txt_response.json()
    assert txt_data["status"] == "added"
    assert txt_data["chunks_added"] >= 1
    assert txt_data["synced_to_storage"] is True

    # 2. Subir recurso HTML
    add_html_response = client.post(
        "/add-resource",
        headers=ADMIN_HEADERS,
        files={
            "file": (
                "skills.html",
                b"<html><body><h2>Skills</h2><p>React, TypeScript, LangChain, MySQL.</p></body></html>",
                "text/html",
            )
        },
        data={"resource_type": "html"},
    )
    assert add_html_response.status_code == 201
    assert add_html_response.json()["resource_type"] == "html"

    # 3. Listar recursos almacenados
    resources_response = client.get("/resources", headers=ADMIN_HEADERS)
    assert resources_response.status_code == 200
    assert resources_response.json()["total"] == 2

    # 4. Reindexación completa desde el storage
    reindex_response = client.post("/index", headers=ADMIN_HEADERS)
    assert reindex_response.status_code == 200
    index_data = reindex_response.json()
    assert index_data["files_processed"] == 2
    assert index_data["chunks_indexed"] >= 2
    assert index_data["synced_to_storage"] is True

    # 5. Consulta pública al chatbot
    chat_response = client.post(
        "/chat",
        headers={"X-Forwarded-For": "203.0.113.10"},
        json={"question": "¿Qué experiencia tiene en Python y Cloud Run?"},
    )
    assert chat_response.status_code == 200
    chat_data = chat_response.json()
    assert "Experiencia verificada" in chat_data["answer"]
    assert len(chat_data["sources"]) >= 1
    assert chat_data["token_usage"]["total_tokens"] == 160
    assert chat_data["quota"]["requests_used"] == 1
    assert chat_data["quota"]["tokens_used"] == 160


def test_ip_rate_limit_by_requests_and_tokens(client: TestClient) -> None:
    """Verifica el límite por cantidad de requests y protección contra spoofing de X-Forwarded-For."""
    # Cargar un documento base para responder consultas
    client.post(
        "/add-resource",
        headers=ADMIN_HEADERS,
        files={"file": ("cv.txt", b"Experiencia en FastAPI y React.", "text/plain")},
        data={"resource_type": "txt"},
    )

    first_ip_headers = {"X-Forwarded-For": "198.51.100.5"}
    second_ip_headers = {"X-Forwarded-For": "198.51.100.99"}

    # El límite configurado es de 3 requests / 500 tokens (cada llamada simulada consume 160 tokens)
    for expected_requests in (1, 2, 3):
        response = client.post(
            "/chat",
            headers=first_ip_headers,
            json={"question": f"Pregunta {expected_requests}"},
        )
        assert response.status_code == 200
        assert response.json()["quota"]["requests_used"] == expected_requests

    # La cuarta consulta desde la misma IP debe ser bloqueada con 429
    blocked_response = client.post(
        "/chat",
        headers=first_ip_headers,
        json={"question": "Pregunta 4"},
    )
    assert blocked_response.status_code == 429
    assert "Retry-After" in blocked_response.headers

    # Falsificar una IP a la izquierda en X-Forwarded-For NO debe evadir el límite
    spoofed_response = client.post(
        "/chat",
        headers={"X-Forwarded-For": "1.2.3.4, 198.51.100.5"},
        json={"question": "Intento spoof"},
    )
    assert spoofed_response.status_code == 429

    # Otra IP distinta debe poder consultar normalmente
    other_ip_response = client.post(
        "/chat",
        headers=second_ip_headers,
        json={"question": "Hola desde otra IP"},
    )
    assert other_ip_response.status_code == 200
    assert other_ip_response.json()["quota"]["requests_used"] == 1


def test_token_budget_rate_limit(tmp_path: Path) -> None:
    """Comprueba que se bloquee una IP al agotar su presupuesto de tokens aunque queden requests."""
    settings = Settings(
        _env_file=None,
        admin_api_token="tok",
        google_api_key="fake",
        database_url=f"sqlite:///{tmp_path / 'tokens.db'}",
        run_migrations_on_startup=True,
        storage_backend="local",
        local_storage_dir=str(tmp_path / "storage"),
        chroma_persist_dir=str(tmp_path / "chroma"),
        max_requests_per_ip=50,
        max_tokens_per_ip=200,
    )
    app = create_app(
        settings=settings,
        llm=FakePortfolioChatModel(prompt_tokens=150, completion_tokens=60),
        embeddings=DeterministicFakeEmbeddings(),
    )
    with TestClient(app) as test_client:
        test_client.post(
            "/add-resource",
            headers={"Authorization": "Bearer tok"},
            files={"file": ("bio.txt", b"Ingeniero de software full stack.", "text/plain")},
            data={"resource_type": "txt"},
        )
        first_response = test_client.post(
            "/chat",
            headers={"X-Forwarded-For": "203.0.113.77"},
            json={"question": "Contame sobre su experiencia"},
        )
        assert first_response.status_code == 200
        assert first_response.json()["quota"]["tokens_used"] == 210

        second_response = test_client.post(
            "/chat",
            headers={"X-Forwarded-For": "203.0.113.77"},
            json={"question": "Segunda pregunta"},
        )
        assert second_response.status_code == 429


def test_cloud_run_cold_start_restores_chroma_snapshot(tmp_path: Path) -> None:
    """Simula un cold start de Cloud Run comprobando la restauración del snapshot de Chroma."""
    storage_dir = tmp_path / "shared_storage"
    first_chroma_dir = tmp_path / "instance_1_chroma"
    second_chroma_dir = tmp_path / "instance_2_chroma"

    first_settings = Settings(
        _env_file=None,
        storage_backend="local",
        local_storage_dir=str(storage_dir),
        chroma_persist_dir=str(first_chroma_dir),
        sync_chroma_with_storage=True,
    )
    first_rag_service = RAGService(
        settings=first_settings,
        storage_service=LocalStorageService(first_settings),
        llm=FakePortfolioChatModel(),
        embeddings=DeterministicFakeEmbeddings(),
    )
    first_rag_service.initialize()
    first_rag_service.add_resource(
        filename="cv.txt",
        content=b"Experiencia demostrada en Kubernetes, Cloud Run y FastAPI.",
        resource_type=ResourceType.TXT,
    )
    assert first_rag_service.get_chunk_count() >= 1

    # Simular un nuevo contenedor de Cloud Run con /tmp/chroma_db completamente vacío
    second_settings = Settings(
        _env_file=None,
        storage_backend="local",
        local_storage_dir=str(storage_dir),
        chroma_persist_dir=str(second_chroma_dir),
        sync_chroma_with_storage=True,
    )
    second_rag_service = RAGService(
        settings=second_settings,
        storage_service=LocalStorageService(second_settings),
        llm=FakePortfolioChatModel(),
        embeddings=DeterministicFakeEmbeddings(),
    )
    second_rag_service.initialize()
    assert second_rag_service.get_chunk_count() >= 1


def test_chat_rejects_oversized_history(client: TestClient) -> None:
    """Verifica que /chat rechace con 422 un historial que supere MAX_HISTORY_TURNS * 2."""
    # Por defecto max_history_turns=4 -> máximo 8 mensajes
    oversized_history = [
        {"role": "user" if index % 2 == 0 else "assistant", "content": f"Mensaje {index}"}
        for index in range(9)
    ]
    response = client.post(
        "/chat",
        headers={"X-Forwarded-For": "203.0.113.55"},
        json={"question": "Pregunta con historial demasiado largo", "history": oversized_history},
    )
    assert response.status_code == 422
    assert "maximum allowed limit" in response.json()["detail"]


def test_resources_return_updated_at_and_description_on_reupload(client: TestClient) -> None:
    """Verifica que /add-resource y /resources expongan updated_at y description y actualicen al resubir."""
    first_upload = client.post(
        "/add-resource",
        headers=ADMIN_HEADERS,
        files={
            "file": (
                "linkedin_recommendations_received.csv",
                b"First Name,Text\nAna,Gran trabajo en equipo.\n",
                "text/csv",
            )
        },
        data={
            "resource_type": "csv",
            "description": "Recomendaciones recibidas en LinkedIn",
        },
    )
    assert first_upload.status_code == 201
    first_body = first_upload.json()
    assert first_body["description"] == "Recomendaciones recibidas en LinkedIn"
    assert first_body["updated_at"] is not None

    resources_resp = client.get("/resources", headers=ADMIN_HEADERS)
    assert resources_resp.status_code == 200
    items = resources_resp.json()["resources"]
    assert len(items) == 1
    assert items[0]["name"] == "linkedin_recommendations_received.csv"
    assert items[0]["description"] == "Recomendaciones recibidas en LinkedIn"
    assert items[0]["updated_at"] is not None

    # Resubir el mismo CSV con una fila adicional actualiza updated_at sin duplicar chunks anteriores
    second_upload = client.post(
        "/add-resource",
        headers=ADMIN_HEADERS,
        files={
            "file": (
                "linkedin_recommendations_received.csv",
                b"First Name,Text\nAna,Gran trabajo en equipo.\nCarlos,Excelente liderazgo.\n",
                "text/csv",
            )
        },
        data={"resource_type": "csv"},
    )
    assert second_upload.status_code == 201
    assert second_upload.json()["chunks_added"] == 2
    assert second_upload.json()["updated_at"] >= first_body["updated_at"]

    # El conteo total en /health debe ser 2 (los 2 nuevos, reemplazando el viejo)
    health_resp = client.get("/health", headers=ADMIN_HEADERS)
    assert health_resp.status_code == 200
    assert health_resp.json()["vector_store_chunks"] == 2


def test_invalid_or_mismatched_file_is_not_uploaded_to_storage(client: TestClient) -> None:
    """Verifica que un archivo con extensión incorrecta o corrupto devuelva 400 sin subirse al bucket."""
    # 1. Extensión .csv enviada con resource_type=pdf
    mismatch_resp = client.post(
        "/add-resource",
        headers=ADMIN_HEADERS,
        files={
            "file": (
                "Common_Interview_Questions.csv",
                b"Keywords,Question,Answer\npython,Q,A\n",
                "text/csv",
            )
        },
        data={"resource_type": "pdf"},
    )
    assert mismatch_resp.status_code == 400
    assert "does not match" in mismatch_resp.json()["detail"]

    # 2. Archivo con extensión .pdf pero contenido corrupto
    corrupt_pdf_resp = client.post(
        "/add-resource",
        headers=ADMIN_HEADERS,
        files={
            "file": (
                "broken.pdf",
                b"esto no es un archivo pdf valido",
                "application/pdf",
            )
        },
        data={"resource_type": "pdf"},
    )
    assert corrupt_pdf_resp.status_code == 400
    assert "could not be parsed" in corrupt_pdf_resp.json()["detail"]

    # Confirmar que ninguno de los dos archivos quedó guardado en el storage ni en Chroma
    resources_resp = client.get("/resources", headers=ADMIN_HEADERS)
    assert resources_resp.status_code == 200
    assert resources_resp.json()["total"] == 0

    health_resp = client.get("/health", headers=ADMIN_HEADERS)
    assert health_resp.status_code == 200
    assert health_resp.json()["vector_store_chunks"] == 0


def test_delete_resource_endpoint(client: TestClient) -> None:
    """Verifica DELETE /resources/{filename}: auth, 404 y borrado en storage + Chroma."""
    assert client.delete("/resources/missing.csv").status_code == 401
    assert client.delete("/resources/missing.csv", headers=ADMIN_HEADERS).status_code == 404

    upload_resp = client.post(
        "/add-resource",
        headers=ADMIN_HEADERS,
        files={"file": ("to_delete.txt", b"Texto temporal para probar borrado.", "text/plain")},
        data={"resource_type": "txt"},
    )
    assert upload_resp.status_code == 201
    assert client.get("/health", headers=ADMIN_HEADERS).json()["vector_store_chunks"] >= 1

    delete_resp = client.delete("/resources/to_delete.txt", headers=ADMIN_HEADERS)
    assert delete_resp.status_code == 200
    body = delete_resp.json()
    assert body["status"] == "deleted"
    assert body["filename"] == "to_delete.txt"
    assert body["deleted_from_storage"] is True
    assert body["chunks_deleted"] >= 1
    assert body["synced_to_storage"] is True

    # Confirmar que ya no figura en /resources ni en Chroma
    assert client.get("/resources", headers=ADMIN_HEADERS).json()["total"] == 0
    assert client.get("/health", headers=ADMIN_HEADERS).json()["vector_store_chunks"] == 0
