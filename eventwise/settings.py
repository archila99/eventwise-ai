"""Application settings from environment variables (and ``.env`` in the project root).

All paths are resolved against the project root, so commands work from any
working directory. Values are read once per ``Settings`` instance; tests build
their own instance with explicit overrides.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
DEFAULT_DATABASE_URL = "postgresql://eventwise:eventwise@127.0.0.1:5433/eventwise"


def load_env_file(path: Path | None = None) -> None:
    """Load ``.env`` without overriding variables that are already set."""
    path = path or PROJECT_ROOT / ".env"
    if not path.is_file():
        return
    try:
        from dotenv import load_dotenv
    except ImportError:  # pragma: no cover - python-dotenv is a pinned dependency
        return
    load_dotenv(path, override=False)


def _bool(value: str | None, default: bool) -> bool:
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _path(value: str | None, default: Path) -> Path:
    if not value:
        return default
    p = Path(value).expanduser()
    return p if p.is_absolute() else PROJECT_ROOT / p


def is_local_url(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in LOCAL_HOSTS


@dataclass(frozen=True)
class Settings:
    data_dir: Path = PROJECT_ROOT / "var"
    database_url: str = DEFAULT_DATABASE_URL
    model_cache_dir: Path = PROJECT_ROOT / ".cache" / "models"
    embedding_model: str = "sentence-transformers/all-MiniLM-L6-v2"

    llm_provider: str = "ollama"  # ollama | openai_compatible
    llm_base_url: str = "http://127.0.0.1:11434"
    llm_model: str = "qwen3.5:9b-q4_K_M"
    llm_api_key: str = ""
    llm_timeout_s: float = 300.0
    llm_connect_timeout_s: float = 5.0
    llm_num_ctx: int = 16384
    llm_max_output_tokens: int = 1200
    llm_temperature: float = 0.2
    llm_keep_alive: str = "30m"
    offline: bool = True  # refuse non-local LLM endpoints and model downloads

    host: str = "127.0.0.1"
    port: int = 8000
    max_file_mb: int = 100
    max_upload_mb: int = 300
    extraction_timeout_s: int = 1800
    log_level: str = "INFO"
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def database(self) -> str:
        return self.database_url

    @property
    def documents_dir(self) -> Path:
        return self.data_dir / "documents"

    @property
    def extracted_dir(self) -> Path:
        return self.data_dir / "extracted"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def logs_dir(self) -> Path:
        return self.data_dir / "logs"

    def with_overrides(self, **values: Any) -> "Settings":
        return replace(self, **values)

    def validate(self) -> None:
        if self.llm_provider not in ("ollama", "openai_compatible"):
            raise ValueError(f"EVENTWISE_LLM_PROVIDER must be 'ollama' or 'openai_compatible', got {self.llm_provider!r}")
        if self.offline and not is_local_url(self.database_url):
            raise ValueError("Offline mode allows only a local database. Set EVENTWISE_OFFLINE=false to allow a remote one.")
        if self.offline and not is_local_url(self.llm_base_url):
            raise ValueError(
                f"Offline mode allows only local LLM endpoints; {self.llm_base_url} is not local. "
                "Set EVENTWISE_OFFLINE=false to allow it explicitly."
            )
        if self.host not in LOCAL_HOSTS:
            raise ValueError("EVENTWISE_HOST must be a loopback address (127.0.0.1, localhost or ::1).")

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None, load_dotenv: bool = True) -> "Settings":
        if env is None:
            if load_dotenv:
                load_env_file()
            env = dict(os.environ)
        d = cls()
        g = env.get
        data_dir = _path(g("EVENTWISE_DATA_DIR"), d.data_dir)
        settings = cls(
            data_dir=data_dir,
            database_url=g("EVENTWISE_DATABASE_URL") or d.database_url,
            model_cache_dir=_path(g("EVENTWISE_MODEL_CACHE"), d.model_cache_dir),
            embedding_model=g("EVENTWISE_EMBEDDING_MODEL") or d.embedding_model,
            llm_provider=(g("EVENTWISE_LLM_PROVIDER") or d.llm_provider).strip().lower(),
            llm_base_url=(g("EVENTWISE_LLM_BASE_URL") or d.llm_base_url).rstrip("/"),
            llm_model=g("EVENTWISE_LLM_MODEL") or d.llm_model,
            llm_api_key=g("EVENTWISE_LLM_API_KEY") or "",
            llm_timeout_s=float(g("EVENTWISE_LLM_TIMEOUT") or d.llm_timeout_s),
            llm_num_ctx=int(g("EVENTWISE_LLM_NUM_CTX") or d.llm_num_ctx),
            llm_max_output_tokens=int(g("EVENTWISE_LLM_MAX_TOKENS") or d.llm_max_output_tokens),
            llm_temperature=float(g("EVENTWISE_LLM_TEMPERATURE") or d.llm_temperature),
            llm_keep_alive=g("EVENTWISE_LLM_KEEP_ALIVE") or d.llm_keep_alive,
            offline=_bool(g("EVENTWISE_OFFLINE"), d.offline),
            host=g("EVENTWISE_HOST") or d.host,
            port=int(g("EVENTWISE_PORT") or d.port),
            max_file_mb=int(g("EVENTWISE_MAX_FILE_MB") or d.max_file_mb),
            max_upload_mb=int(g("EVENTWISE_MAX_UPLOAD_MB") or d.max_upload_mb),
            extraction_timeout_s=int(g("EVENTWISE_EXTRACTION_TIMEOUT") or d.extraction_timeout_s),
            log_level=(g("EVENTWISE_LOG_LEVEL") or d.log_level).upper(),
        )
        return settings

    def public_dict(self) -> dict[str, Any]:
        """Settings safe to show in the UI (no API key)."""
        out = {}
        for f in fields(self):
            if f.name in ("llm_api_key", "extra", "database_url"):
                continue
            value = getattr(self, f.name)
            out[f.name] = str(value) if isinstance(value, Path) else value
        parsed = urlparse(self.database)
        shown = self.database
        if parsed.password:
            shown = self.database.replace(parsed.password, "****", 1)
        out["database"] = shown
        out["llm_api_key_set"] = bool(self.llm_api_key)
        return out
