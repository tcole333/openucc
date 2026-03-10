import json
import logging
from datetime import UTC, datetime

from openucc.config import settings


class JsonLogFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "timestamp": datetime.now(UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, separators=(",", ":"))


def configure_logging(*, force: bool = False, level: str | None = None) -> None:
    log_level = (level or settings.log_level or "INFO").upper()
    use_json = settings.log_json if settings.log_json is not None else settings.app_env == "production"
    noisy_level = log_level if log_level == "DEBUG" else "WARNING"

    handler = logging.StreamHandler()
    if use_json:
        handler.setFormatter(JsonLogFormatter())
    else:
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))

    root = logging.getLogger()
    if root.handlers and not force:
        root.setLevel(log_level)
        return

    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(log_level)

    for logger_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logging.getLogger(logger_name).setLevel(log_level)
    for logger_name in ("sqlalchemy.engine", "httpx", "httpcore"):
        logging.getLogger(logger_name).setLevel(noisy_level)
