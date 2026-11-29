"""Structured JSON logging to ``var/logs/eventwise.log`` plus readable stderr."""

from __future__ import annotations

import json
import logging
import logging.handlers
from datetime import datetime, timezone
from pathlib import Path

_STANDARD = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        data = {"ts": datetime.fromtimestamp(record.created, timezone.utc).isoformat(timespec="milliseconds"),
                "level": record.levelname, "logger": record.name, "msg": record.getMessage()}
        for key, value in record.__dict__.items():
            if key not in _STANDARD and not key.startswith("_"):
                data[key] = value
        if record.exc_info:
            data["exc"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


def configure_logging(logs_dir: Path, level: str = "INFO") -> None:
    root = logging.getLogger()
    if getattr(root, "_eventwise_configured", False):
        return
    logs_dir.mkdir(parents=True, exist_ok=True)
    root.setLevel(level.upper())
    file_handler = logging.handlers.RotatingFileHandler(logs_dir / "eventwise.log", maxBytes=10_000_000,
                                                        backupCount=5, encoding="utf-8")
    file_handler.setFormatter(JsonFormatter())
    stderr = logging.StreamHandler()
    stderr.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(file_handler)
    root.addHandler(stderr)
    for noisy in ("httpx", "httpcore", "urllib3", "sentence_transformers", "multipart"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    root._eventwise_configured = True  # type: ignore[attr-defined]
