-- Embeddings of completed turns, used only to find earlier messages in the same
-- conversation. Document embeddings stay in the embeddings table. Deleting a
-- conversation removes these rows through the message and conversation keys.

CREATE TABLE message_embeddings (
    message_id      BIGINT PRIMARY KEY REFERENCES messages (id) ON DELETE CASCADE,
    conversation_id BIGINT NOT NULL REFERENCES conversations (id) ON DELETE CASCADE,
    model           TEXT    NOT NULL,
    dim             INTEGER NOT NULL CHECK (dim > 0 AND dim <= 384),
    embedding       vector(384) NOT NULL,
    search_text     TEXT    NOT NULL
);
CREATE INDEX idx_message_embeddings_conversation ON message_embeddings (conversation_id);
CREATE INDEX idx_message_embeddings_cosine ON message_embeddings USING hnsw (embedding vector_cosine_ops);
