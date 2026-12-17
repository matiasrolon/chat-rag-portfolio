import hashlib
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.embeddings import Embeddings
from langchain_core.language_models.chat_models import SimpleChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult

from app.config import Settings
from app.main import create_app


class DeterministicFakeEmbeddings(Embeddings):
    """Embeddings deterministas y livianos para ejecutar tests sin conexión ni consumo de créditos."""

    def __init__(self, dimensions: int = 16) -> None:
        self.dimensions = dimensions

    def _embed(self, text: str) -> list[float]:
        digest = hashlib.sha256(text.encode("utf-8")).digest()
        return [digest[i] / 255.0 for i in range(self.dimensions)]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


class FakePortfolioChatModel(SimpleChatModel):
    """Modelo de chat simulado que devuelve respuestas predecibles y métricas de tokens."""

    prompt_tokens: int = 120
    completion_tokens: int = 40

    @property
    def _llm_type(self) -> str:
        return "fake-gemini-flash"

    def _call(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> str:
        return "Respuesta de prueba basada en la experiencia laboral del portfolio."

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: Any = None,
        **kwargs: Any,
    ) -> ChatResult:
        last_user_message = messages[-1].content if messages else ""
        answer = f"Experiencia verificada para: {last_user_message}"
        ai_message = AIMessage(
            content=answer,
            usage_metadata={
                "input_tokens": self.prompt_tokens,
                "output_tokens": self.completion_tokens,
                "total_tokens": self.prompt_tokens + self.completion_tokens,
            },
        )
        return ChatResult(generations=[ChatGeneration(message=ai_message)])


@pytest.fixture
def test_settings(tmp_path: Path) -> Settings:
    """Genera una configuración aislada con SQLite temporal y almacenamiento local."""
    return Settings(
        _env_file=None,
        portfolio_owner_name="Matías Test",
        admin_api_token="super-secret-admin-token",
        google_api_key="fake-key",
        gemini_model="gemini-2.5-flash-lite",
        database_url=f"sqlite:///{tmp_path / 'test.db'}",
        run_migrations_on_startup=True,
        storage_backend="local",
        local_storage_dir=str(tmp_path / "local_storage"),
        chroma_persist_dir=str(tmp_path / "chroma_db"),
        sync_chroma_with_storage=True,
        max_requests_per_ip=3,
        max_tokens_per_ip=500,
        rate_limit_window_hours=24,
        chunk_size=300,
        chunk_overlap=50,
        retriever_k=3,
        trusted_proxy_count=1,
    )


@pytest.fixture
def client(test_settings: Settings) -> TestClient:
    """Crea un cliente de pruebas FastAPI con modelos simulados."""
    app = create_app(
        settings=test_settings,
        llm=FakePortfolioChatModel(),
        embeddings=DeterministicFakeEmbeddings(),
    )
    with TestClient(app) as test_client:
        yield test_client
