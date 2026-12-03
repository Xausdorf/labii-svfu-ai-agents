CREATE TABLE homework_submission_links (
    id uuid PRIMARY KEY,
    assignment_id uuid NOT NULL REFERENCES homework_assignments ON DELETE CASCADE,
    label text NOT NULL CHECK (char_length(btrim(label)) BETWEEN 1 AND 100),
    token_hash bytea NOT NULL UNIQUE CHECK (octet_length(token_hash) = 32),
    expires_at timestamptz NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    revoked_at timestamptz,
    submitted_at timestamptz,
    submission text CHECK (char_length(btrim(submission)) BETWEEN 1 AND 16000),
    filename text CHECK (char_length(filename) <= 180),
    CHECK ((submitted_at IS NULL) = (submission IS NULL)),
    CHECK ((submitted_at IS NULL) = (filename IS NULL))
);
CREATE INDEX homework_submission_links_assignment ON homework_submission_links (assignment_id, created_at DESC, id);
CREATE UNIQUE INDEX homework_submission_links_recipient ON homework_submission_links (assignment_id, label)
    WHERE revoked_at IS NULL;
