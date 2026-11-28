CREATE TABLE catalog_courses (
    id text PRIMARY KEY CHECK (btrim(id) <> ''),
    name text NOT NULL CHECK (btrim(name) <> ''),
    public_demo boolean NOT NULL DEFAULT false
);

CREATE TABLE catalog_groups (
    code text PRIMARY KEY CHECK (btrim(code) <> '')
);

CREATE TABLE catalog_course_groups (
    course_id text NOT NULL REFERENCES catalog_courses(id) ON DELETE CASCADE,
    group_code text NOT NULL REFERENCES catalog_groups(code),
    PRIMARY KEY (course_id, group_code)
);

CREATE TABLE catalog_course_access (
    profile_id text NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    course_id text NOT NULL REFERENCES catalog_courses(id) ON DELETE CASCADE,
    PRIMARY KEY (profile_id, course_id)
);
CREATE INDEX catalog_course_access_course_idx ON catalog_course_access (course_id);

CREATE TABLE catalog_lessons (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    seed_key text UNIQUE,
    course_id text NOT NULL,
    group_code text NOT NULL,
    starts_at timestamptz NOT NULL,
    ends_at timestamptz NOT NULL CHECK (ends_at > starts_at),
    topic text NOT NULL CHECK (btrim(topic) <> ''),
    kind text NOT NULL DEFAULT '',
    room text NOT NULL DEFAULT '',
    FOREIGN KEY (course_id, group_code) REFERENCES catalog_course_groups(course_id, group_code)
);
CREATE INDEX catalog_lessons_start_idx ON catalog_lessons (starts_at);
CREATE INDEX catalog_lessons_course_start_idx ON catalog_lessons (course_id, starts_at);

CREATE TABLE catalog_documents (
    id text PRIMARY KEY CHECK (btrim(id) <> ''),
    course_id text NOT NULL REFERENCES catalog_courses(id) ON DELETE CASCADE,
    title text NOT NULL CHECK (btrim(title) <> '')
);
CREATE INDEX catalog_documents_course_idx ON catalog_documents (course_id);

CREATE TABLE catalog_sections (
    source_id text PRIMARY KEY CHECK (btrim(source_id) <> ''),
    document_id text NOT NULL REFERENCES catalog_documents(id) ON DELETE CASCADE,
    heading text NOT NULL CHECK (btrim(heading) <> ''),
    content text NOT NULL CHECK (btrim(content) <> '')
);
CREATE INDEX catalog_sections_document_idx ON catalog_sections (document_id);
