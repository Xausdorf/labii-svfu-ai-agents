CREATE TABLE homework_assignments (
    id uuid PRIMARY KEY,
    owner text NOT NULL REFERENCES profiles ON DELETE CASCADE,
    subject_id uuid,
    course_id text NOT NULL,
    group_code text NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    content jsonb NOT NULL,
    confirmation uuid,
    published_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    FOREIGN KEY (owner, subject_id) REFERENCES subjects (owner, id),
    CHECK (published_at IS NULL OR confirmation IS NOT NULL)
);
CREATE INDEX homework_assignments_owner_updated ON homework_assignments (owner, updated_at DESC, id);

CREATE TABLE homework_reviews (
    id uuid PRIMARY KEY,
    assignment_id uuid NOT NULL REFERENCES homework_assignments ON DELETE CASCADE,
    assignment_version integer NOT NULL,
    version integer NOT NULL CHECK (version > 0),
    submission text NOT NULL,
    filename text NOT NULL,
    criteria jsonb NOT NULL,
    items jsonb NOT NULL,
    summary text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX homework_reviews_assignment ON homework_reviews (assignment_id, updated_at DESC, id);
