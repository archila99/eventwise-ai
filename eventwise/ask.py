"""Ask the library a question from the terminal (local model, saved as a conversation).

    python -m eventwise.ask "question" [--conversation ID] [--doc DOCUMENT_ID ...] [--json]

Uses the same database, retrieval and Ollama model as the web application.
"""

from __future__ import annotations

import argparse
import json
import sys

from .settings import Settings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ask the local library a question.")
    parser.add_argument("question")
    parser.add_argument("--conversation", type=int, help="Continue an existing conversation (follow-up)")
    parser.add_argument("--doc", type=int, action="append", default=[], help="Restrict to document IDs")
    parser.add_argument("--json", action="store_true", help="Print the saved answer as JSON")
    args = parser.parse_args(argv)

    from .chat import ChatService
    from .db import Database, apply_migrations
    from .db.repositories import ConversationRepository, DocumentRepository
    from .indexing.embeddings import SentenceTransformerEmbedder
    from .library.search import LibraryIndex, SearchFilters

    settings = Settings.from_env()
    settings.validate()
    if not Database(settings.database).reachable():
        print(f"ERROR: no library database at {settings.database}. Start the database "
              "(`docker compose up -d`) and run `python -m eventwise.admin migrate`.", file=sys.stderr)
        return 2
    db = Database(settings.database)
    apply_migrations(db)
    embedder = SentenceTransformerEmbedder(settings.embedding_model, str(settings.model_cache_dir),
                                           allow_download=False)
    chat = ChatService(settings, db, LibraryIndex(DocumentRepository(db), settings, embedder))
    conversation_id = args.conversation or ConversationRepository(db).create()
    final = None
    for event in chat.ask_stream(conversation_id, args.question, SearchFilters(document_ids=args.doc)):
        if event["type"] == "token" and not args.json:
            print(event["text"], end="", flush=True)
        elif event["type"] in ("done", "error"):
            final = event
    if final is None:
        return 1
    if final["type"] == "error":
        print(f"\nERROR: {final['message']}", file=sys.stderr)
        return 1
    message = final["message"]
    if args.json:
        print(json.dumps(message, ensure_ascii=False, indent=1, default=str))
        return 0
    print(f"\n\nSupport from sources: {message['sufficiency']}")
    for c in message["citations"]:
        edition = f", {c['edition']}" if c.get("edition") else ""
        section = f" — {c['section']}" if c.get("section") else ""
        print(f"[{c['marker']}] {c['document_title']}{edition}, {c['locator']}{section}  (id {c['element_key']})")
    for warning in (message.get("metadata") or {}).get("warnings", []):
        print(f"WARNING: {warning}")
    print(f"\nConversation {conversation_id} (continue with --conversation {conversation_id})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
