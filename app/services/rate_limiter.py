from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db.models import ChatAuditLog, IPRateLimit


def _utcnow_naive() -> datetime:
    """Devuelve la fecha y hora actual en UTC sin zona horaria para compatibilidad con PostgreSQL/SQLite."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class RateLimitStatus:
    """Estado de cuota de requests y tokens para una IP."""

    ip_address: str
    requests_used: int
    requests_limit: int
    tokens_used: int
    tokens_limit: int
    window_hours: int
    retry_after_seconds: int


class RateLimitExceededError(Exception):
    """Se lanza cuando una IP supera el límite configurado de requests o de tokens."""

    def __init__(self, message: str, status: RateLimitStatus) -> None:
        super().__init__(message)
        self.message = message
        self.status = status


class RateLimiterService:
    """Persiste y valida los límites de requests y tokens por IP en PostgreSQL."""

    def __init__(self, settings: Settings) -> None:
        self.max_requests = settings.max_requests_per_ip
        self.max_tokens = settings.max_tokens_per_ip
        self.window_hours = settings.rate_limit_window_hours

    def _get_or_create_record(self, db: Session, ip_address: str, now: datetime) -> IPRateLimit:
        """Obtiene el registro de la IP (con bloqueo de fila en PostgreSQL) o lo crea si no existe."""
        stmt = select(IPRateLimit).where(IPRateLimit.ip_address == ip_address)
        dialect_name = db.bind.dialect.name if db.bind is not None else ""
        if dialect_name != "sqlite":
            stmt = stmt.with_for_update()

        record = db.execute(stmt).scalar_one_or_none()
        if record is not None:
            return record

        new_record = IPRateLimit(
            ip_address=ip_address,
            request_count=0,
            tokens_used=0,
            window_start=now,
            last_request_at=now,
            updated_at=now,
        )
        db.add(new_record)
        try:
            db.flush()
            return new_record
        except IntegrityError:
            # Si otra petición concurrente insertó la misma IP al mismo tiempo, se reintenta la lectura
            db.rollback()
            record = db.execute(stmt).scalar_one()
            return record

    def _retry_after(self, window_start: datetime, now: datetime) -> int:
        """Calcula los segundos restantes hasta que se reinicie la ventana actual."""
        window_end = window_start + timedelta(hours=self.window_hours)
        remaining = int((window_end - now).total_seconds())
        return max(remaining, 1)

    def check_and_reserve_request(self, db: Session, ip_address: str) -> RateLimitStatus:
        """Verifica la cuota de la IP e incrementa request_count de forma atómica antes de llamar al LLM."""
        now = _utcnow_naive()
        window_delta = timedelta(hours=self.window_hours)

        record = self._get_or_create_record(db, ip_address, now)

        # Reiniciar los contadores si la ventana de tiempo ya expiró
        if now - record.window_start >= window_delta:
            record.window_start = now
            record.request_count = 0
            record.tokens_used = 0

        retry_after = self._retry_after(record.window_start, now)

        if record.request_count >= self.max_requests:
            status = RateLimitStatus(
                ip_address=ip_address,
                requests_used=record.request_count,
                requests_limit=self.max_requests,
                tokens_used=record.tokens_used,
                tokens_limit=self.max_tokens,
                window_hours=self.window_hours,
                retry_after_seconds=retry_after,
            )
            db.rollback()
            raise RateLimitExceededError(
                f"Límite de consultas excedido para esta IP ({self.max_requests} consultas cada {self.window_hours}h).",
                status=status,
            )

        if record.tokens_used >= self.max_tokens:
            status = RateLimitStatus(
                ip_address=ip_address,
                requests_used=record.request_count,
                requests_limit=self.max_requests,
                tokens_used=record.tokens_used,
                tokens_limit=self.max_tokens,
                window_hours=self.window_hours,
                retry_after_seconds=retry_after,
            )
            db.rollback()
            raise RateLimitExceededError(
                f"Límite de tokens excedido para esta IP ({self.max_tokens} tokens cada {self.window_hours}h).",
                status=status,
            )

        record.request_count += 1
        record.last_request_at = now
        record.updated_at = now
        db.commit()

        return RateLimitStatus(
            ip_address=ip_address,
            requests_used=record.request_count,
            requests_limit=self.max_requests,
            tokens_used=record.tokens_used,
            tokens_limit=self.max_tokens,
            window_hours=self.window_hours,
            retry_after_seconds=retry_after,
        )

    def record_token_usage(
        self,
        db: Session,
        ip_address: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
    ) -> RateLimitStatus:
        """Registra el consumo real de tokens del LLM para la IP y guarda una entrada de auditoría."""
        now = _utcnow_naive()
        safe_prompt = max(0, int(prompt_tokens))
        safe_completion = max(0, int(completion_tokens))
        safe_total = max(0, int(total_tokens)) or (safe_prompt + safe_completion)

        record = self._get_or_create_record(db, ip_address, now)
        record.tokens_used += safe_total
        record.last_request_at = now
        record.updated_at = now

        audit = ChatAuditLog(
            ip_address=ip_address,
            prompt_tokens=safe_prompt,
            completion_tokens=safe_completion,
            total_tokens=safe_total,
            created_at=now,
        )
        db.add(audit)
        db.commit()

        return RateLimitStatus(
            ip_address=ip_address,
            requests_used=record.request_count,
            requests_limit=self.max_requests,
            tokens_used=record.tokens_used,
            tokens_limit=self.max_tokens,
            window_hours=self.window_hours,
            retry_after_seconds=self._retry_after(record.window_start, now),
        )
