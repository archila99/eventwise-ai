-- Optional code attached to a user message. Null for text-only questions and for answers.
ALTER TABLE messages ADD COLUMN code TEXT;
ALTER TABLE messages ADD COLUMN code_language TEXT;
