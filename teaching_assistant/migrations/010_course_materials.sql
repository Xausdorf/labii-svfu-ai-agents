CREATE TABLE course_material_uploads (
    id uuid PRIMARY KEY,
    owner text NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    course_id text NOT NULL CHECK (btrim(course_id) <> ''),
    filename varchar(220) NOT NULL CHECK (btrim(filename) <> ''),
    digest bytea NOT NULL CHECK (octet_length(digest) = 32),
    fragments text[] NOT NULL CHECK (cardinality(fragments) > 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (owner, course_id, filename, digest)
);
