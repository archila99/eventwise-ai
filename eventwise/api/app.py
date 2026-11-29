"""Local web application: library, cited chat, learning items and settings.

Everything runs on this machine: PostgreSQL on localhost, the MiniLM embedder in
process, and generation through the OpenAI Responses API. The server binds to
loopback only, rejects foreign Host/Origin headers and requires a custom
header on state-changing requests, so other websites cannot drive it.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Literal

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from ..chat import ChatService, normalise_question
from ..db import Database, IntegrityViolation, NotFound, apply_migrations, migration_status
from ..db.repositories import ConversationRepository, DocumentRepository, LearningRepository
from ..library.search import LibraryIndex, SearchFilters
from ..library.service import EXTRACTOR_VERSION, LibraryService
from ..library.storage import UploadRejected
from ..llm import LLMError, create_provider
from ..logging_setup import configure_logging
from ..settings import LOCAL_HOSTS, PROJECT_ROOT, Settings

log = logging.getLogger(__name__)

FRONTEND_DIR = PROJECT_ROOT / "frontend"
CSRF_HEADER = "x-eventwise-request"
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
JSON_BODY_LIMIT = 1024 * 1024
IMAGE_NAME = re.compile(r"^[\w.-]{1,200}\.(png|jpe?g|webp)$")
MEDIA_TYPES = {"pdf": "application/pdf",
               "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document"}
SECURITY_HEADERS = {
    "Content-Security-Policy": ("default-src 'self'; img-src 'self' data: blob:; style-src 'self'; "
                                "script-src 'self'; object-src 'self'; frame-src 'self'; frame-ancestors 'self'; "
                                "base-uri 'none'; form-action 'self'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "X-Frame-Options": "SAMEORIGIN",
}


# ======================================================================= request bodies
class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FiltersBody(Strict):
    document_ids: list[int] = Field(default_factory=list, max_length=200)
    tag_ids: list[int] = Field(default_factory=list, max_length=50)
    language: str | None = Field(default=None, max_length=40)
    kinds: list[Literal["text", "table", "figure", "code"]] = Field(default_factory=list)

    def to_filters(self) -> SearchFilters:
        return SearchFilters(document_ids=self.document_ids, tag_ids=self.tag_ids,
                             language=(self.language or None), kinds=list(self.kinds))


class AskBody(Strict):
    question: str = Field(min_length=1, max_length=4000)
    code: str | None = Field(default=None, max_length=20000)
    language: str | None = Field(default=None, max_length=40)
    filters: FiltersBody = Field(default_factory=FiltersBody)


class RegenerateBody(Strict):
    filters: FiltersBody | None = None


class TagBody(Strict):
    kind: Literal["topic", "language", "technology", "category", "tag"]
    name: str = Field(min_length=1, max_length=80)


class DocumentPatch(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=300)
    authors: str | None = Field(default=None, max_length=300)
    edition: str | None = Field(default=None, max_length=80)
    publisher: str | None = Field(default=None, max_length=200)
    published_year: int | None = Field(default=None, ge=1800, le=2200)
    description: str | None = Field(default=None, max_length=4000)
    tags: list[TagBody] | None = Field(default=None, max_length=50)


class ConversationBody(Strict):
    title: str = Field(default="", max_length=120)


class RenameBody(Strict):
    title: str = Field(min_length=1, max_length=120)


class SettingsBody(Strict):
    llm_model: str | None = Field(default=None, max_length=200)
    temperature: float | None = None
    num_ctx: int | None = None
    max_tokens: int | None = None
    top_k: int | None = None
    candidate_k: int | None = None
    rrf_k: int | None = None
    bm25_weight: float | None = None
    dense_weight: float | None = None
    history_turns: int | None = None
    context_token_budget: int | None = None
    summary_batch_turns: int | None = None
    memory_hits: int | None = None
    condense_followups: bool | None = None
    use_vision: bool | None = None


class SaveBody(Strict):
    message_id: int
    title: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=10000)


class SavedPatch(Strict):
    title: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=10000)


class BookmarkBody(Strict):
    document_id: int
    title: str = Field(min_length=1, max_length=200)
    version_id: int | None = None
    page: int | None = Field(default=None, ge=1)
    element_key: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=10000)


class BookmarkPatch(Strict):
    title: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=10000)


class NoteBody(Strict):
    title: str = Field(default="", max_length=200)
    body: str = Field(default="", max_length=50000)
    document_id: int | None = None
    version_id: int | None = None
    page: int | None = Field(default=None, ge=1)
    element_key: str | None = Field(default=None, max_length=200)
    message_id: int | None = None


class NotePatch(Strict):
    title: str | None = Field(default=None, max_length=200)
    body: str | None = Field(default=None, max_length=50000)


# ======================================================================= helpers
def _host_allowed(host_header: str) -> bool:
    host = host_header.strip().lower()
    if host.startswith("["):
        host = host[1:host.find("]")] if "]" in host else host
    else:
        host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    return host in LOCAL_HOSTS


def _origin_allowed(origin: str, host_header: str) -> bool:
    from urllib.parse import urlsplit

    parts = urlsplit(origin)
    return parts.scheme in ("http", "https") and parts.netloc.lower() == host_header.strip().lower()


def _sse(events: Iterator[dict[str, Any]]) -> StreamingResponse:
    def body() -> Iterator[bytes]:
        try:
            for event in events:
                yield f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n".encode()
        except Exception as exc:  # report instead of cutting the stream silently
            log.exception("stream failed")
            message = exc.user_message if isinstance(exc, LLMError) else "The answer could not be completed."
            yield f"data: {json.dumps({'type': 'error', 'message': message})}\n\n".encode()

    return StreamingResponse(body(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def _backup_before_migration(settings: Settings, db: Database) -> Path | None:
    status = migration_status(db)
    if not status["pending"] or status["current"] == 0:
        return None
    settings.backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    target = settings.backups_dir / f"eventwise-pre-migration-{stamp}.sql"
    db.backup(target)
    log.info("pre-migration backup written", extra={"event": "backup", "path": str(target)})
    return target


# ======================================================================= application
def create_app(settings: Settings | None = None, embedder=None, provider_factory=None,
               isolate_extraction: bool = True, start_worker: bool = True) -> FastAPI:
    """Build the application. Tests inject an embedder, a fake model provider and temp settings."""
    settings = settings or Settings.from_env()
    settings.validate()
    provider_factory = provider_factory or create_provider

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for d in (settings.data_dir, settings.documents_dir, settings.extracted_dir, settings.logs_dir):
            d.mkdir(parents=True, exist_ok=True)
        configure_logging(settings.logs_dir, settings.log_level)
        db = Database(settings.database)
        _backup_before_migration(settings, db)
        applied = apply_migrations(db)
        if applied:
            log.info("migrations applied", extra={"event": "migrate", "versions": applied})
        chosen = embedder
        if chosen is None:
            from ..indexing.embeddings import LockedEmbedder, SentenceTransformerEmbedder

            chosen = LockedEmbedder(SentenceTransformerEmbedder(settings.embedding_model,
                                                                str(settings.model_cache_dir),
                                                                allow_download=False))
        library = LibraryService(settings, db, chosen, isolate_extraction=isolate_extraction)
        index = LibraryIndex(library.repo, settings, chosen)
        chat = ChatService(settings, db, index, provider_factory)
        app.state.settings, app.state.db, app.state.library = settings, db, library
        app.state.index, app.state.chat, app.state.embedder = index, chat, chosen
        app.state.embedder_error = None

        def warm() -> None:
            try:
                chosen.encode(["warm-up"])
                index.retriever()
            except Exception as exc:
                app.state.embedder_error = f"{type(exc).__name__}: {exc}"
                log.exception("embedding model could not be loaded")

        app.state.warmup = threading.Thread(target=warm, name="eventwise-warmup", daemon=True)
        app.state.warmup.start()
        if start_worker:
            library.start()
        log.info("eventwise started", extra={"event": "startup", "host": settings.host, "port": settings.port,
                                             "db": str(settings.database), "model": chat.runtime().llm_model})
        yield
        library.stop()

    app = FastAPI(title="EventWise", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)

    # ------------------------------------------------------------ middleware
    @app.middleware("http")
    async def guard(request: Request, call_next):
        started = time.perf_counter()
        host = request.headers.get("host", "")
        if not _host_allowed(host):
            return JSONResponse({"detail": "Requests must use localhost."}, status_code=421)
        if request.method in UNSAFE_METHODS and request.url.path.startswith("/api/"):
            origin = request.headers.get("origin")
            if origin and not _origin_allowed(origin, host):
                return JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
            if request.headers.get(CSRF_HEADER) != "1":
                return JSONResponse({"detail": f"Missing {CSRF_HEADER} header."}, status_code=403)
            limit = settings.max_upload_mb * 1024 * 1024 if request.url.path == "/api/documents" \
                else JSON_BODY_LIMIT
            length = request.headers.get("content-length")
            if length is None and request.method != "DELETE" and "chunked" in \
                    request.headers.get("transfer-encoding", ""):
                return JSONResponse({"detail": "Content-Length is required."}, status_code=411)
            if length is not None and (not length.isdigit() or int(length) > limit):
                return JSONResponse({"detail": f"Request too large (limit {limit // (1024 * 1024)} MB)."},
                                    status_code=413)
        response = await call_next(request)
        for key, value in SECURITY_HEADERS.items():
            response.headers.setdefault(key, value)
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
            log.info("request", extra={"event": "request", "method": request.method, "path": request.url.path,
                                       "status": response.status_code,
                                       "ms": round((time.perf_counter() - started) * 1000, 1)})
        return response

    # ------------------------------------------------------------ errors
    @app.exception_handler(NotFound)
    async def not_found(_, exc: NotFound):
        return JSONResponse({"detail": f"Not found: {exc}"}, status_code=404)

    @app.exception_handler(IntegrityViolation)
    async def conflict(_, exc: IntegrityViolation):
        return JSONResponse({"detail": "The change conflicts with existing data."}, status_code=409)

    @app.exception_handler(UploadRejected)
    async def rejected(_, exc: UploadRejected):
        return JSONResponse({"detail": str(exc)}, status_code=exc.status_code)

    @app.exception_handler(LLMError)
    async def llm_error(_, exc: LLMError):
        return JSONResponse({"detail": exc.user_message}, status_code=exc.status_code)

    @app.exception_handler(ValueError)
    async def bad_value(_, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=400)

    @app.exception_handler(Exception)
    async def unexpected(request: Request, exc: Exception):
        log.exception("unhandled error", extra={"event": "error", "path": request.url.path})
        return JSONResponse({"detail": "Internal error. Details are in var/logs/eventwise.log."}, status_code=500)

    @app.exception_handler(RequestValidationError)
    async def invalid(_, exc: RequestValidationError):
        problems = "; ".join(f"{'.'.join(str(p) for p in e['loc'][1:]) or 'body'}: {e['msg']}"
                             for e in exc.errors()[:5])
        return JSONResponse({"detail": f"Invalid request: {problems}"}, status_code=422)

    def st(request: Request):
        return request.app.state

    # ------------------------------------------------------------ status and settings
    @app.get("/api/health")
    def health(request: Request) -> dict[str, Any]:
        s = st(request)
        db_info: dict[str, Any] = {"url": settings.database.split("@")[-1]}
        try:
            mig = migration_status(s.db)
            with s.db.read() as conn:
                size = conn.execute("SELECT pg_database_size(current_database())").fetchone()[0]
            db_info.update(ok=True, schema_version=mig["current"], latest_schema=mig["latest"],
                           size_mb=round(size / 1e6, 2), **DocumentRepository(s.db).counts())
        except Exception as exc:
            db_info.update(ok=False, error=str(exc))
        runtime = s.chat.runtime()
        try:
            llm = s.chat.provider(runtime.llm_model).health()
        except Exception as exc:
            llm = {"reachable": False, "error": str(exc)}
        llm["model"] = runtime.llm_model
        llm["query_model"] = runtime.query_model
        names = list(dict.fromkeys([*(llm.get("models") or []), runtime.query_model, runtime.llm_model]))
        llm["models"] = names
        llm["model_available"] = bool(llm.get("reachable")) and runtime.llm_model in names
        llm.pop("error", None) if llm.get("reachable") else None
        emb = s.embedder
        embedder_info = {"name": emb.name, "dim": emb.dim, "loaded": bool(getattr(emb, "loaded", True)),
                         "error": s.embedder_error}
        ok = db_info.get("ok") and llm.get("reachable") and llm["model_available"] and not s.embedder_error
        return {"status": "ok" if ok else "degraded", "offline": settings.offline, "database": db_info,
                "llm": llm, "embedder": embedder_info, "processing": s.library.status(),
                "index": s.index.stats(), "extractor_version": EXTRACTOR_VERSION}

    @app.get("/api/settings")
    def get_settings(request: Request) -> dict[str, Any]:
        from dataclasses import asdict

        from ..chat import RUNTIME_LIMITS

        return {"runtime": asdict(st(request).chat.runtime()), "limits": RUNTIME_LIMITS,
                "server": settings.public_dict()}

    @app.put("/api/settings")
    def put_settings(request: Request, body: SettingsBody) -> dict[str, Any]:
        from dataclasses import asdict

        values = body.model_dump(exclude_none=True)
        return {"runtime": asdict(st(request).chat.update_runtime(values))}

    @app.get("/api/models")
    def models(request: Request) -> dict[str, Any]:
        provider = st(request).chat.provider()
        out = []
        for m in provider.list_models():
            try:
                caps = sorted(provider.capabilities(m["name"]))
            except LLMError:
                caps = []
            out.append({**m, "capabilities": caps})
        runtime = st(request).chat.runtime()
        return {"models": out, "current": runtime.llm_model, "query_model": runtime.query_model}

    @app.get("/api/usage")
    def usage(request: Request, conversation_id: int | None = None) -> dict[str, Any]:
        return st(request).chat.usage.summary(conversation_id)

    # ------------------------------------------------------------ documents
    @app.get("/api/documents")
    def list_documents(request: Request, q: str | None = Query(None, max_length=200),
                       tag: list[int] = Query(default_factory=list),
                       status: Literal["queued", "processing", "ready", "failed"] | None = None) -> dict[str, Any]:
        return {"documents": DocumentRepository(st(request).db).list_documents(q, tag, status),
                "extractor_version": EXTRACTOR_VERSION}

    @app.post("/api/documents", status_code=202)
    def upload(request: Request, files: list[UploadFile] = File(...), document_id: int | None = Form(None),
               version_label: str | None = Form(None, max_length=80)) -> dict[str, Any]:
        if len(files) > 50:
            raise HTTPException(400, "Upload at most 50 files at once.")
        try:
            results = st(request).library.upload([(f.filename or "", f.file) for f in files], document_id,
                                                 version_label)
        finally:
            for f in files:
                f.file.close()
        return {"results": [r.to_dict() for r in results]}

    @app.get("/api/documents/{document_id}")
    def get_document(request: Request, document_id: int) -> dict[str, Any]:
        return DocumentRepository(st(request).db).get_document(document_id)

    @app.patch("/api/documents/{document_id}")
    def patch_document(request: Request, document_id: int, body: DocumentPatch) -> dict[str, Any]:
        repo = DocumentRepository(st(request).db)
        fields = body.model_dump(exclude_none=True, exclude={"tags"})
        tags = [t.model_dump() for t in body.tags] if body.tags is not None else None
        repo.update_document(document_id, fields, tags)
        return repo.get_document(document_id)

    @app.delete("/api/documents/{document_id}", status_code=204)
    def delete_document(request: Request, document_id: int) -> None:
        st(request).library.delete_document(document_id)

    @app.post("/api/versions/{version_id}/reprocess", status_code=202)
    def reprocess(request: Request, version_id: int) -> dict[str, Any]:
        st(request).library.reprocess(version_id)
        return {"version_id": version_id, "status": "queued"}

    @app.get("/api/versions/{version_id}/file")
    def original_file(request: Request, version_id: int, download: bool = False) -> FileResponse:
        library = st(request).library
        version = library.repo.version(version_id)
        path = library.store.resolve(settings.data_dir, version["stored_path"])
        if not path.is_file():
            raise HTTPException(404, "The original file is missing from the document store.")
        return FileResponse(path, media_type=MEDIA_TYPES[version["file_type"]],
                            filename=version["original_filename"],
                            content_disposition_type="attachment" if download or version["file_type"] != "pdf"
                            else "inline")

    @app.get("/api/versions/{version_id}/elements")
    def elements(request: Request, version_id: int, page: int | None = Query(None, ge=1),
                 around: str | None = Query(None, max_length=200),
                 limit: int = Query(80, ge=1, le=400)) -> dict[str, Any]:
        repo = DocumentRepository(st(request).db)
        version = repo.version(version_id)
        out = repo.elements(version_id, page, around, limit)
        out["version"] = {k: version.get(k) for k in ("id", "document_id", "file_type", "page_count",
                                                      "original_filename", "doc_key", "label")}
        return out

    @app.get("/api/versions/{version_id}/images/{name}")
    def image(request: Request, version_id: int, name: str) -> FileResponse:
        if not IMAGE_NAME.match(name):
            raise HTTPException(400, "Invalid image name.")
        version = DocumentRepository(st(request).db).version(version_id)
        base = (settings.extracted_dir / version["doc_key"] / "images").resolve()
        path = (base / name).resolve()
        if path.parent != base or not path.is_file():
            raise HTTPException(404, "Image not found.")
        return FileResponse(path)

    @app.get("/api/tags")
    def tags(request: Request) -> dict[str, Any]:
        return {"tags": DocumentRepository(st(request).db).list_tags()}

    @app.get("/api/search")
    def search(request: Request, q: str = Query(..., min_length=1, max_length=500),
               document_id: list[int] = Query(default_factory=list), tag: list[int] = Query(default_factory=list),
               language: str | None = Query(None, max_length=40),
               kind: list[Literal["text", "table", "figure", "code"]] = Query(default_factory=list),
               limit: int = Query(10, ge=1, le=50)) -> dict[str, Any]:
        s = st(request)
        filters = SearchFilters(document_id, tag, language, list(kind))
        cfg = replace(s.chat.runtime().retrieval_config(), top_k=limit)
        response = s.index.search(q, filters, cfg)
        docs = s.index.documents
        results = []
        for r in response.results:
            info = docs.get(r.doc_id, {})
            location = r.location or {}
            results.append({"element_key": r.element_id, "kind": r.kind, "score": round(r.score, 5),
                            "document_id": info.get("document_id"), "version_id": info.get("version_id"),
                            "document_title": info.get("title") or r.doc_name, "file_type": info.get("file_type"),
                            "page": r.page, "page_label": r.page_label, "section_path": r.section_path,
                            "outline": location.get("outline") or [], "language": location.get("language"),
                            "content": r.content[:1500]})
        return {"query": q, "results": results, "warnings": response.warnings}

    # ------------------------------------------------------------ conversations
    @app.get("/api/conversations")
    def conversations(request: Request, q: str | None = Query(None, max_length=200),
                      limit: int = Query(100, ge=1, le=500)) -> dict[str, Any]:
        return {"conversations": ConversationRepository(st(request).db).list(limit, q)}

    @app.post("/api/conversations", status_code=201)
    def new_conversation(request: Request, body: ConversationBody) -> dict[str, Any]:
        repo = ConversationRepository(st(request).db)
        return repo.get(repo.create(body.title))

    @app.get("/api/conversations/{conversation_id}")
    def get_conversation(request: Request, conversation_id: int) -> dict[str, Any]:
        return ConversationRepository(st(request).db).get(conversation_id)

    @app.patch("/api/conversations/{conversation_id}")
    def rename_conversation(request: Request, conversation_id: int, body: RenameBody) -> dict[str, Any]:
        repo = ConversationRepository(st(request).db)
        repo.rename(conversation_id, body.title)
        return repo.get(conversation_id)

    @app.delete("/api/conversations/{conversation_id}", status_code=204)
    def delete_conversation(request: Request, conversation_id: int) -> None:
        ConversationRepository(st(request).db).delete(conversation_id)

    @app.post("/api/conversations/{conversation_id}/messages")
    def ask(request: Request, conversation_id: int, body: AskBody, stream: bool = True):
        chat: ChatService = st(request).chat
        if not chat.conversations.exists(conversation_id):
            raise NotFound(f"conversation {conversation_id}")
        question = normalise_question(body.question)
        if not question:
            raise HTTPException(400, "Enter a question.")
        events = chat.ask_stream(conversation_id, question, body.filters.to_filters(),
                                 code=body.code, language=body.language)
        if stream:
            return _sse(events)
        final = None
        for event in events:
            if event["type"] in ("done", "error"):
                final = event
        if final and final["type"] == "error":
            return JSONResponse(final, status_code=final.get("status_code", 502))
        return final

    @app.post("/api/messages/{message_id}/regenerate")
    def regenerate(request: Request, message_id: int, body: RegenerateBody | None = None):
        chat: ChatService = st(request).chat
        chat.conversations.message(message_id)  # 404 before streaming starts
        filters = body.filters.to_filters() if body and body.filters else None
        return _sse(chat.regenerate_stream(message_id, filters))

    # ------------------------------------------------------------ learning
    @app.get("/api/saved")
    def saved(request: Request, q: str | None = Query(None, max_length=200)) -> dict[str, Any]:
        return {"saved": LearningRepository(st(request).db).list_saved(q)}

    @app.post("/api/saved", status_code=201)
    def save(request: Request, body: SaveBody) -> dict[str, Any]:
        return {"id": LearningRepository(st(request).db).save_answer(body.message_id, body.title, body.note)}

    @app.patch("/api/saved/{saved_id}", status_code=204)
    def patch_saved(request: Request, saved_id: int, body: SavedPatch) -> None:
        LearningRepository(st(request).db).update_saved(saved_id, body.title, body.note)

    @app.delete("/api/saved/{saved_id}", status_code=204)
    def delete_saved(request: Request, saved_id: int) -> None:
        LearningRepository(st(request).db).delete_saved(saved_id)

    @app.get("/api/bookmarks")
    def bookmarks(request: Request, document_id: int | None = None) -> dict[str, Any]:
        return {"bookmarks": LearningRepository(st(request).db).list_bookmarks(document_id)}

    @app.post("/api/bookmarks", status_code=201)
    def add_bookmark(request: Request, body: BookmarkBody) -> dict[str, Any]:
        return {"id": LearningRepository(st(request).db).add_bookmark(**body.model_dump())}

    @app.patch("/api/bookmarks/{bookmark_id}", status_code=204)
    def patch_bookmark(request: Request, bookmark_id: int, body: BookmarkPatch) -> None:
        LearningRepository(st(request).db).update_bookmark(bookmark_id, body.title, body.note)

    @app.delete("/api/bookmarks/{bookmark_id}", status_code=204)
    def delete_bookmark(request: Request, bookmark_id: int) -> None:
        LearningRepository(st(request).db).delete_bookmark(bookmark_id)

    @app.get("/api/notes")
    def notes(request: Request, q: str | None = Query(None, max_length=200),
              document_id: int | None = None) -> dict[str, Any]:
        return {"notes": LearningRepository(st(request).db).list_notes(q, document_id)}

    @app.post("/api/notes", status_code=201)
    def add_note(request: Request, body: NoteBody) -> dict[str, Any]:
        return {"id": LearningRepository(st(request).db).add_note(**body.model_dump())}

    @app.patch("/api/notes/{note_id}", status_code=204)
    def patch_note(request: Request, note_id: int, body: NotePatch) -> None:
        LearningRepository(st(request).db).update_note(note_id, body.title, body.body)

    @app.delete("/api/notes/{note_id}", status_code=204)
    def delete_note(request: Request, note_id: int) -> None:
        LearningRepository(st(request).db).delete_note(note_id)

    # ------------------------------------------------------------ frontend
    index_file = FRONTEND_DIR / "index.html"

    @app.get("/", include_in_schema=False)
    def frontend() -> FileResponse:
        if not index_file.is_file():
            raise HTTPException(404, "Frontend not found.")
        return FileResponse(index_file, headers={"Cache-Control": "no-cache"})

    if FRONTEND_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="frontend")
    return app
