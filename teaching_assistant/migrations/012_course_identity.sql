-- Keep the existing subject UUID as the identity of a teacher's course.
-- Retain the old columns and identifiers so the previous release can read the original records.
ALTER TABLE subjects ALTER COLUMN name TYPE varchar(200);
ALTER TABLE calendar_edits ADD COLUMN subject_id uuid;
ALTER TABLE calendar_edits ADD FOREIGN KEY (owner, subject_id) REFERENCES subjects (owner, id);
ALTER TABLE homework_submission_links ADD COLUMN legacy_course_link boolean NOT NULL DEFAULT true;
ALTER TABLE homework_submission_links ALTER COLUMN legacy_course_link SET DEFAULT false;

CREATE TABLE personal_course_aliases (
    owner text NOT NULL,
    legacy_id text NOT NULL CHECK (legacy_id ~ '^(personal:|retired:).+$'),
    subject_id uuid NOT NULL,
    PRIMARY KEY (owner, legacy_id),
    FOREIGN KEY (owner, subject_id) REFERENCES subjects (owner, id) ON DELETE CASCADE
);
CREATE INDEX personal_course_aliases_subject ON personal_course_aliases (owner, subject_id);

-- An owner who lost catalog access could still read their retained calendar edits
-- as personal:<title>. Match those old references only when both IDs are unique.
WITH calendar_fallbacks AS (
    SELECT DISTINCT e.owner, 'personal:' || e.course_name AS legacy_id,
           'retired:' || e.linked_course_id AS retired_id
    FROM calendar_edits e
    LEFT JOIN demo_accounts demo ON demo.profile_id = e.owner
    LEFT JOIN catalog_lessons source ON source.id = e.source_lesson_id
    LEFT JOIN catalog_courses source_course ON source_course.id = source.course_id
    LEFT JOIN catalog_course_access source_access ON (source_access.profile_id, source_access.course_id) =
        (e.owner, source.course_id)
    LEFT JOIN catalog_courses linked ON linked.id = e.linked_course_id
    LEFT JOIN catalog_course_access linked_access ON (linked_access.profile_id, linked_access.course_id) =
        (e.owner, linked.id)
    WHERE NOT e.deleted
        AND (source.id IS NULL OR source_course.public_demo
            OR (demo.profile_id IS NULL AND source_access.profile_id IS NOT NULL))
        AND (linked.id IS NULL OR CASE WHEN demo.profile_id IS NOT NULL THEN NOT linked.public_demo
            ELSE linked_access.profile_id IS NULL END)
), retired_titles AS (
    SELECT owner, retired_id, count(*) AS title_count
    FROM calendar_fallbacks WHERE retired_id IS NOT NULL GROUP BY owner, retired_id
), fallback_matches AS (
    SELECT f.owner, f.legacy_id, min(f.retired_id) AS retired_id,
           count(*) > 1 OR COALESCE(max(t.title_count), 0) > 1 AS ambiguous
    FROM calendar_fallbacks f LEFT JOIN retired_titles t USING (owner, retired_id)
    GROUP BY f.owner, f.legacy_id
), legacy AS (
    SELECT owner, legacy_id FROM fallback_matches
    UNION
    SELECT owner, course_id FROM course_material_uploads WHERE left(course_id, 9) = 'personal:'
    UNION
    SELECT owner, course_id FROM homework_assignments WHERE left(course_id, 9) = 'personal:'
), candidates AS MATERIALIZED (
    SELECT l.owner, l.legacy_id, f.retired_id, substr(l.legacy_id, 10) AS name, gen_random_uuid() AS subject_id
    FROM legacy l LEFT JOIN fallback_matches f USING (owner, legacy_id)
    WHERE f.ambiguous IS NOT TRUE AND btrim(substr(l.legacy_id, 10)) <> '' AND NOT EXISTS (
        SELECT 1 FROM subjects s WHERE s.owner = l.owner
        AND lower(btrim(regexp_replace(s.name, '[[:space:]]+', ' ', 'g')) COLLATE pg_catalog."und-x-icu") =
            lower(btrim(regexp_replace(substr(l.legacy_id, 10), '[[:space:]]+', ' ', 'g')) COLLATE pg_catalog."und-x-icu")
    )
), inserted AS (
    INSERT INTO subjects (id, owner, name)
        SELECT subject_id, owner, left(name, 200) FROM candidates
    RETURNING id
)
INSERT INTO personal_course_aliases (owner, legacy_id, subject_id)
    SELECT c.owner, c.legacy_id, c.subject_id FROM candidates c JOIN inserted i ON i.id = c.subject_id
    UNION ALL
    SELECT c.owner, c.retired_id, c.subject_id FROM candidates c JOIN inserted i ON i.id = c.subject_id
        WHERE c.retired_id IS NOT NULL;

UPDATE calendar_edits e SET subject_id = a.subject_id
FROM personal_course_aliases a
WHERE e.owner = a.owner AND a.legacy_id = 'personal:' || e.course_name
    AND e.linked_course_id IS NULL AND NOT e.deleted;
