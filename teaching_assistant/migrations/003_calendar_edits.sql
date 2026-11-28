CREATE TABLE calendar_edits (
    owner text NOT NULL REFERENCES profiles(id) ON DELETE CASCADE,
    id text NOT NULL,
    source_lesson_id bigint REFERENCES catalog_lessons(id) ON DELETE CASCADE,
    revision bigint NOT NULL CHECK (revision > 0),
    deleted boolean NOT NULL DEFAULT false,
    course_name varchar(200),
    linked_course_id text REFERENCES catalog_courses(id) ON DELETE SET NULL,
    group_code varchar(80) NOT NULL DEFAULT '',
    starts_at timestamptz,
    ends_at timestamptz,
    topic varchar(300) NOT NULL DEFAULT '',
    kind varchar(100) NOT NULL DEFAULT '',
    room varchar(120) NOT NULL DEFAULT '',
    PRIMARY KEY (owner, id),
    CHECK (CASE WHEN source_lesson_id IS NULL
           THEN id ~ '^personal:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
           ELSE id = 'catalog:' || source_lesson_id::text END),
    CHECK (deleted OR (course_name IS NOT NULL AND btrim(course_name) <> ''
           AND starts_at IS NOT NULL AND ends_at IS NOT NULL AND ends_at > starts_at))
);
CREATE INDEX calendar_edits_owner_time ON calendar_edits (owner, starts_at) WHERE NOT deleted;
CREATE INDEX calendar_edits_source ON calendar_edits (source_lesson_id) WHERE source_lesson_id IS NOT NULL;
