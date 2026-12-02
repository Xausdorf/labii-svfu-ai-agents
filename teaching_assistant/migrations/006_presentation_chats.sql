-- The first turn can be retried after closing a newly created presentation chat.
ALTER TABLE chats DROP CONSTRAINT chats_messages_check;
ALTER TABLE chats ADD CHECK (jsonb_typeof(messages) = 'array' AND jsonb_array_length(messages) <= 1000);

CREATE TABLE presentation_chats (
    chat_id varchar(128) PRIMARY KEY REFERENCES chats(id) ON DELETE CASCADE,
    brief text NOT NULL CHECK (length(trim(brief)) BETWEEN 1 AND 2000),
    slides jsonb NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(slides) = 'array' AND jsonb_array_length(slides) <= 256),
    theme text NOT NULL CHECK (theme IN ('cobalt', 'meadow', 'vermilion')),
    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0)
);
