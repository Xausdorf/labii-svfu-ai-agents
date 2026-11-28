CREATE TABLE profiles (
    id text PRIMARY KEY,
    login varchar(48) UNIQUE,
    display_name varchar(80) NOT NULL CHECK (length(trim(display_name)) > 0),
    password_hash text,
    CHECK ((login IS NULL) = (password_hash IS NULL))
);

CREATE TABLE sessions (
    token_hash bytea PRIMARY KEY CHECK (octet_length(token_hash) = 32),
    owner text NOT NULL REFERENCES profiles ON DELETE CASCADE,
    guest_owner text REFERENCES profiles ON DELETE SET NULL,
    expires timestamptz NOT NULL
);
CREATE INDEX sessions_expires ON sessions (expires);
CREATE INDEX sessions_owner ON sessions (owner);
CREATE INDEX sessions_guest ON sessions (guest_owner) WHERE guest_owner IS NOT NULL;

CREATE TABLE subjects (
    id uuid PRIMARY KEY,
    owner text NOT NULL REFERENCES profiles ON DELETE CASCADE,
    name varchar(80) NOT NULL CHECK (length(trim(name)) > 0),
    position bigint GENERATED ALWAYS AS IDENTITY,
    UNIQUE (owner, id)
);
CREATE INDEX subjects_owner_position ON subjects (owner, position);

CREATE TABLE chats (
    id varchar(128) PRIMARY KEY CHECK (length(id) > 0),
    owner text NOT NULL REFERENCES profiles ON DELETE CASCADE,
    title varchar(200) NOT NULL CHECK (length(trim(title)) > 0),
    model_id varchar(200),
    subject_id uuid,
    messages jsonb NOT NULL CHECK (jsonb_typeof(messages) = 'array' AND jsonb_array_length(messages) BETWEEN 1 AND 1000),
    updated_at timestamptz NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    FOREIGN KEY (owner, subject_id) REFERENCES subjects (owner, id)
);
CREATE INDEX chats_owner_updated ON chats (owner, updated_at DESC, id);
CREATE INDEX chats_subject ON chats (owner, subject_id) WHERE subject_id IS NOT NULL;

CREATE TABLE deleted_chats (
    owner text NOT NULL REFERENCES profiles ON DELETE CASCADE,
    id varchar(128) NOT NULL CHECK (length(id) > 0),
    PRIMARY KEY (owner, id)
);
