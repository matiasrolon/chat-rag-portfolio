import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.config import Settings
from app.dependencies import (
    get_app_settings,
    get_client_ip,
    get_db,
    get_rag_service,
    get_rate_limiter,
)
from app.schemas import ChatRequest, ChatResponse, QuotaUsage
from app.services.rag_service import RAGService
from app.services.rate_limiter import RateLimiterService, RateLimitExceededError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["Chat"])


@router.post("/chat", response_model=ChatResponse)
def chat_with_portfolio(
    payload: ChatRequest,
    client_ip: str = Depends(get_client_ip),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_app_settings),
    rate_limiter: RateLimiterService = Depends(get_rate_limiter),
    rag_service: RAGService = Depends(get_rag_service),
) -> ChatResponse:
    """Endpoint público del RAG para responder consultas sobre experiencia laboral y proyectos."""
    question = payload.question.strip()
    if not question:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="La pregunta no puede estar vacía.",
        )
    if len(question) > settings.max_question_chars:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"La pregunta excede el máximo permitido de "
                f"{settings.max_question_chars} caracteres."
            ),
        )

    max_history_messages = settings.max_history_turns * 2
    if len(payload.history) > max_history_messages:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                f"El historial excede el máximo permitido de "
                f"{max_history_messages} mensajes ({settings.max_history_turns} turnos)."
            ),
        )

    # Verificar cuota de requests y tokens de la IP antes de llamar al LLM
    logger.info(
        "Nueva consulta /chat | ip=%s | question_chars=%d | history_messages=%d",
        client_ip,
        len(question),
        len(payload.history),
    )
    try:
        rate_limiter.check_and_reserve_request(db, client_ip)
    except RateLimitExceededError as exc:
        logger.warning(
            "Rate limit excedido en /chat | ip=%s | requests=%d/%d | tokens=%d/%d",
            client_ip,
            exc.status.requests_used,
            exc.status.requests_limit,
            exc.status.tokens_used,
            exc.status.tokens_limit,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail={
                "message": exc.message,
                "requests_used": exc.status.requests_used,
                "requests_limit": exc.status.requests_limit,
                "tokens_used": exc.status.tokens_used,
                "tokens_limit": exc.status.tokens_limit,
                "retry_after_seconds": exc.status.retry_after_seconds,
            },
            headers={"Retry-After": str(exc.status.retry_after_seconds)},
        ) from exc

    # Ejecutar recuperación en Chroma y generación de respuesta con Gemini
    try:
        rag_result = rag_service.chat(question=question, history=payload.history)
    except Exception as exc:
        logger.exception("Error al generar respuesta RAG para la IP %s: %s", client_ip, exc)
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Error al generar la respuesta con el modelo de IA. Intenta nuevamente.",
        ) from exc

    # Registrar el consumo real de tokens en PostgreSQL para la IP actual
    updated_quota = rate_limiter.record_token_usage(
        db=db,
        ip_address=client_ip,
        prompt_tokens=rag_result.token_usage.prompt_tokens,
        completion_tokens=rag_result.token_usage.completion_tokens,
        total_tokens=rag_result.token_usage.total_tokens,
    )
    logger.info(
        "Respuesta /chat completada | ip=%s | sources=%d | total_tokens=%d | quota_req=%d/%d | quota_tok=%d/%d",
        client_ip,
        len(rag_result.sources),
        rag_result.token_usage.total_tokens,
        updated_quota.requests_used,
        updated_quota.requests_limit,
        updated_quota.tokens_used,
        updated_quota.tokens_limit,
    )

    return ChatResponse(
        answer=rag_result.answer,
        sources=rag_result.sources,
        token_usage=rag_result.token_usage,
        quota=QuotaUsage(
            requests_used=updated_quota.requests_used,
            requests_limit=updated_quota.requests_limit,
            tokens_used=updated_quota.tokens_used,
            tokens_limit=updated_quota.tokens_limit,
            window_hours=updated_quota.window_hours,
        ),
    )
