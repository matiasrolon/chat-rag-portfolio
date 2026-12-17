import logging
import sys
import time
from typing import Any

from starlette.types import ASGIApp, Message, Receive, Scope, Send


def configure_logging(level_name: str = "INFO") -> None:
    """
    Configura el logger de la aplicación ('app') para que funcione correctamente bajo Uvicorn.

    Uvicorn configura sus propios handlers antes de importar FastAPI, por lo que
    logging.basicConfig() suele ignorarse. Configurar el namespace 'app' con su propio
    StreamHandler garantiza visibilidad inmediata en local, Docker y Cloud Run.
    """
    level = getattr(logging, level_name.upper(), logging.INFO)
    formatter = logging.Formatter(
        fmt="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    app_logger = logging.getLogger("app")
    app_logger.setLevel(level)
    app_logger.propagate = False

    # Evitar handlers duplicados al recargar con uvicorn --reload o en tests
    app_logger.handlers.clear()

    stream_handler = logging.StreamHandler(sys.stdout)
    stream_handler.setLevel(level)
    stream_handler.setFormatter(formatter)
    app_logger.addHandler(stream_handler)


def mask_secret(value: str) -> str:
    """Enmascara un secreto para logs de depuración mostrando solo longitud y extremos."""
    if not value:
        return "<empty>"
    length = len(value)
    if length <= 4:
        return f"len={length} (****)"
    return f"len={length} ({value[:2]}***{value[-2:]})"


class RequestLoggingMiddleware:
    """Middleware ASGI liviano que registra método, ruta, código de estado y latencia."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self.logger = logging.getLogger("app.http")

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        method = scope.get("method", "UNKNOWN")
        path = scope.get("path", "")
        status_code = 500
        start_time = time.perf_counter()

        async def send_wrapper(message: Message) -> None:
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = int(message["status"])
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = (time.perf_counter() - start_time) * 1000
            log_args: tuple[Any, ...] = (method, path, status_code, duration_ms)
            if status_code >= 500:
                self.logger.error("%s %s -> %d (%.1f ms)", *log_args)
            elif status_code >= 400:
                self.logger.warning("%s %s -> %d (%.1f ms)", *log_args)
            else:
                self.logger.info("%s %s -> %d (%.1f ms)", *log_args)
