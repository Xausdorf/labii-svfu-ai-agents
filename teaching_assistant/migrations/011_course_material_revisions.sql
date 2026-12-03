CREATE TABLE course_material_revisions (
    upload_id uuid NOT NULL REFERENCES course_material_uploads(id) ON DELETE CASCADE,
    version integer NOT NULL CHECK (version >= 2),
    fragments text[] NOT NULL CHECK (cardinality(fragments) > 0),
    PRIMARY KEY (upload_id, version)
);
