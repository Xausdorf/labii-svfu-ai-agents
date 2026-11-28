CREATE TABLE teacher_memories (
    id uuid PRIMARY KEY,
    owner text NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    subject_id uuid,
    note varchar(240) NOT NULL CHECK (length(trim(note)) > 0),
    match_key text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (owner, subject_id) REFERENCES subjects(owner, id) ON DELETE CASCADE,
    UNIQUE (owner, subject_id, match_key)
);

CREATE UNIQUE INDEX teacher_memories_profile_note ON teacher_memories (owner, match_key)
    WHERE subject_id IS NULL;
