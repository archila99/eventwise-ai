-- EventWise library schema, version 1.
-- Timestamps are UTC ISO-8601 strings. JSON columns are validated with json_valid().

CREATE TABLE documents (
    id                 INTEGER PRIMARY KEY,
    title              TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    title_source       TEXT    NOT NULL DEFAULT 'filename' CHECK (title_source IN ('filename', 'metadata', 'user')),
    authors            TEXT,
    edition            TEXT,
    publisher          TEXT,
    published_year     INTEGER CHECK (published_year IS NULL OR published_year BETWEEN 1000 AND 9999),
    description        TEXT,
    source             TEXT    NOT NULL DEFAULT 'upload' CHECK (source IN ('upload', 'legacy_import', 'cli')),
    current_version_id INTEGER REFERENCES document_versions (id) ON DELETE SET NULL,
    created_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_documents_title ON documents (title COLLATE NOCASE);

CREATE TABLE document_versions (
    id                    INTEGER PRIMARY KEY,
    document_id           INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    version_number        INTEGER NOT NULL CHECK (version_number >= 1),
    label                 TEXT,
    content_sha256        TEXT    NOT NULL UNIQUE CHECK (length(content_sha256) = 64),
    doc_key               TEXT    NOT NULL UNIQUE CHECK (length(doc_key) = 16),
    original_filename     TEXT    NOT NULL,
    stored_path           TEXT    NOT NULL,
    file_type             TEXT    NOT NULL CHECK (file_type IN ('pdf', 'docx')),
    size_bytes            INTEGER NOT NULL CHECK (size_bytes > 0),
    page_count            INTEGER CHECK (page_count IS NULL OR page_count >= 0),
    status                TEXT    NOT NULL DEFAULT 'queued'
                                  CHECK (status IN ('queued', 'processing', 'ready', 'failed')),
    stage                 TEXT,
    progress              REAL    NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 1),
    error                 TEXT,
    attempts              INTEGER NOT NULL DEFAULT 0,
    extraction_status     TEXT CHECK (extraction_status IS NULL OR extraction_status IN ('ok', 'partial', 'failed')),
    extractor_version     TEXT,
    units_version         TEXT,
    embedder              TEXT,
    embedding_dim         INTEGER CHECK (embedding_dim IS NULL OR embedding_dim > 0),
    metadata              TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(metadata)),
    stats                 TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(stats)),
    created_at            TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    processing_started_at TEXT,
    processed_at          TEXT,
    UNIQUE (document_id, version_number)
);
CREATE INDEX idx_versions_status ON document_versions (status);
CREATE INDEX idx_versions_document ON document_versions (document_id);

CREATE TABLE pages (
    version_id  INTEGER NOT NULL REFERENCES document_versions (id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL CHECK (page_number >= 1),
    label       TEXT,
    width       REAL,
    height      REAL,
    PRIMARY KEY (version_id, page_number)
);

CREATE TABLE sections (
    id         INTEGER PRIMARY KEY,
    version_id INTEGER NOT NULL REFERENCES document_versions (id) ON DELETE CASCADE,
    ordinal    INTEGER NOT NULL,
    level      INTEGER NOT NULL CHECK (level >= 0),
    title      TEXT    NOT NULL,
    path       TEXT    NOT NULL CHECK (json_valid(path)),
    page_start INTEGER,
    source     TEXT    NOT NULL CHECK (source IN ('outline', 'heading')),
    UNIQUE (version_id, ordinal)
);

CREATE TABLE elements (
    id           INTEGER PRIMARY KEY,
    version_id   INTEGER NOT NULL REFERENCES document_versions (id) ON DELETE CASCADE,
    element_key  TEXT    NOT NULL,
    kind         TEXT    NOT NULL CHECK (kind IN ('heading', 'text', 'table', 'figure', 'code')),
    ordinal      INTEGER NOT NULL,
    page         INTEGER,
    page_label   TEXT,
    section_path TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(section_path)),
    outline      TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(outline)),
    label        TEXT,
    caption      TEXT,
    text         TEXT    NOT NULL DEFAULT '',
    language     TEXT,
    image_path   TEXT,
    data         TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(data)),
    UNIQUE (version_id, element_key)
);
CREATE INDEX idx_elements_version_order ON elements (version_id, ordinal);
CREATE INDEX idx_elements_kind ON elements (kind);

CREATE TABLE chunks (
    id          INTEGER PRIMARY KEY,
    version_id  INTEGER NOT NULL REFERENCES document_versions (id) ON DELETE CASCADE,
    element_id  INTEGER NOT NULL REFERENCES elements (id) ON DELETE CASCADE,
    unit_key    TEXT    NOT NULL,
    ordinal     INTEGER NOT NULL,
    kind        TEXT    NOT NULL,
    content     TEXT    NOT NULL,
    search_text TEXT    NOT NULL,
    unit        TEXT    NOT NULL CHECK (json_valid(unit)),
    UNIQUE (version_id, unit_key)
);
CREATE INDEX idx_chunks_element ON chunks (element_id);

CREATE TABLE embeddings (
    chunk_id INTEGER PRIMARY KEY REFERENCES chunks (id) ON DELETE CASCADE,
    model    TEXT    NOT NULL,
    dim      INTEGER NOT NULL CHECK (dim > 0),
    vector   BLOB    NOT NULL CHECK (length(vector) = dim * 4)
);

CREATE TABLE tags (
    id   INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('topic', 'language', 'technology', 'category', 'tag')),
    name TEXT NOT NULL COLLATE NOCASE CHECK (length(trim(name)) > 0),
    UNIQUE (kind, name)
);

CREATE TABLE document_tags (
    document_id INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    tag_id      INTEGER NOT NULL REFERENCES tags (id) ON DELETE CASCADE,
    PRIMARY KEY (document_id, tag_id)
);
CREATE INDEX idx_document_tags_tag ON document_tags (tag_id);

CREATE TABLE conversations (
    id                 INTEGER PRIMARY KEY,
    title              TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    summary            TEXT,
    summary_message_id INTEGER,
    created_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at         TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_conversations_updated ON conversations (updated_at DESC);

CREATE TABLE messages (
    id              INTEGER PRIMARY KEY,
    conversation_id INTEGER NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    role            TEXT    NOT NULL CHECK (role IN ('user', 'assistant')),
    content         TEXT    NOT NULL,
    status          TEXT    NOT NULL DEFAULT 'complete' CHECK (status IN ('complete', 'error')),
    sufficiency     TEXT CHECK (sufficiency IS NULL OR sufficiency IN ('sufficient', 'partial', 'insufficient')),
    reply_to_id     INTEGER REFERENCES messages (id) ON DELETE CASCADE,
    superseded      INTEGER NOT NULL DEFAULT 0 CHECK (superseded IN (0, 1)),
    model           TEXT,
    retrieval_query TEXT,
    metadata        TEXT    NOT NULL DEFAULT '{}' CHECK (json_valid(metadata)),
    created_at      TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK ((role = 'user' AND reply_to_id IS NULL) OR role = 'assistant')
);
CREATE INDEX idx_messages_conversation ON messages (conversation_id, id);
CREATE INDEX idx_messages_reply ON messages (reply_to_id);

CREATE TABLE citations (
    id             INTEGER PRIMARY KEY,
    message_id     INTEGER NOT NULL REFERENCES messages (id) ON DELETE CASCADE,
    marker         TEXT    NOT NULL,
    ordinal        INTEGER NOT NULL,
    element_key    TEXT    NOT NULL,
    element_id     INTEGER REFERENCES elements (id) ON DELETE SET NULL,
    version_id     INTEGER REFERENCES document_versions (id) ON DELETE SET NULL,
    document_id    INTEGER REFERENCES documents (id) ON DELETE SET NULL,
    document_title TEXT    NOT NULL,
    version_label  TEXT,
    edition        TEXT,
    page           INTEGER,
    page_label     TEXT,
    section        TEXT,
    locator        TEXT    NOT NULL,
    passage        TEXT    NOT NULL,
    kind           TEXT,
    UNIQUE (message_id, marker)
);
CREATE INDEX idx_citations_message ON citations (message_id);
CREATE INDEX idx_citations_document ON citations (document_id);

CREATE TABLE saved_answers (
    id         INTEGER PRIMARY KEY,
    message_id INTEGER REFERENCES messages (id) ON DELETE SET NULL,
    title      TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    question   TEXT    NOT NULL,
    answer     TEXT    NOT NULL,
    citations  TEXT    NOT NULL DEFAULT '[]' CHECK (json_valid(citations)),
    note       TEXT,
    created_at TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE UNIQUE INDEX idx_saved_answers_message ON saved_answers (message_id) WHERE message_id IS NOT NULL;

CREATE TABLE bookmarks (
    id          INTEGER PRIMARY KEY,
    document_id INTEGER NOT NULL REFERENCES documents (id) ON DELETE CASCADE,
    version_id  INTEGER REFERENCES document_versions (id) ON DELETE SET NULL,
    page        INTEGER CHECK (page IS NULL OR page >= 1),
    element_key TEXT,
    title       TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    note        TEXT,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_bookmarks_document ON bookmarks (document_id);

CREATE TABLE notes (
    id          INTEGER PRIMARY KEY,
    title       TEXT    NOT NULL CHECK (length(trim(title)) > 0),
    body        TEXT    NOT NULL DEFAULT '',
    document_id INTEGER REFERENCES documents (id) ON DELETE SET NULL,
    version_id  INTEGER REFERENCES document_versions (id) ON DELETE SET NULL,
    page        INTEGER CHECK (page IS NULL OR page >= 1),
    element_key TEXT,
    message_id  INTEGER REFERENCES messages (id) ON DELETE SET NULL,
    created_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at  TEXT    NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);
CREATE INDEX idx_notes_document ON notes (document_id);
CREATE INDEX idx_notes_updated ON notes (updated_at DESC);

CREATE TABLE app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL CHECK (json_valid(value)),
    updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
);

-- Incremented whenever searchable content changes, so running processes reload their index.
CREATE TABLE library_state (
    id         INTEGER PRIMARY KEY CHECK (id = 1),
    generation INTEGER NOT NULL DEFAULT 0
);
INSERT INTO library_state (id, generation) VALUES (1, 0);
