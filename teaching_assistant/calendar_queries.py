"""Shared view of the schedule visible to the current profile."""

# The calling query supplies viewer(owner) from the authenticated session.
VISIBLE_COURSES = """visible AS (
    SELECT c.id, c.name FROM catalog_courses c
    WHERE CASE WHEN EXISTS (
        SELECT 1 FROM demo_accounts d JOIN viewer v ON v.owner = d.profile_id
    ) THEN c.public_demo ELSE EXISTS (
        SELECT 1 FROM catalog_course_access a JOIN viewer v ON v.owner = a.profile_id
        WHERE a.course_id = c.id
    ) END
)"""
PERSONAL_CTE = """, owned_courses AS (
    SELECT 'subject:' || s.id::text AS id, s.name, s.owner, s.id AS subject_id
    FROM subjects s JOIN viewer v ON v.owner = s.owner
), personal AS (
    SELECT e.id, e.revision, COALESCE(s.id, c.id, 'retired:' || e.linked_course_id, 'personal:' || e.course_name) AS course_id,
           COALESCE(s.name, c.name, e.course_name) AS course, e.group_code, e.topic, e.kind, e.room, e.starts_at, e.ends_at
    FROM calendar_edits e JOIN viewer v ON v.owner = e.owner
    LEFT JOIN visible c ON c.id = e.linked_course_id
    LEFT JOIN personal_course_aliases a ON a.owner = e.owner AND c.id IS NULL AND e.subject_id IS NULL
        AND a.legacy_id = COALESCE('retired:' || e.linked_course_id, 'personal:' || e.course_name)
    LEFT JOIN owned_courses s ON s.owner = e.owner AND s.subject_id = COALESCE(e.subject_id, a.subject_id)
    LEFT JOIN catalog_lessons source ON source.id = e.source_lesson_id
    WHERE NOT e.deleted AND (source.id IS NULL OR source.course_id IN (SELECT id FROM visible)
        OR EXISTS (SELECT 1 FROM catalog_courses prior WHERE prior.id=source.course_id AND prior.public_demo))
)"""

COURSE_DIRECTORY = PERSONAL_CTE + """, legacy_courses AS (
    SELECT course_id AS id, course AS name FROM personal WHERE course_id ~ '^(personal:|retired:)'
    UNION
    SELECT u.course_id, COALESCE(c.name, substr(u.course_id, strpos(u.course_id, ':') + 1))
    FROM course_material_uploads u JOIN viewer v ON v.owner = u.owner
    LEFT JOIN catalog_courses c ON u.course_id = 'retired:' || c.id
    WHERE u.course_id ~ '^(personal:|retired:)' AND NOT EXISTS (
        SELECT 1 FROM personal_course_aliases a WHERE a.owner = u.owner AND a.legacy_id = u.course_id
    )
    UNION
    SELECT h.course_id, substr(h.course_id, 10)
    FROM homework_assignments h JOIN viewer v ON v.owner = h.owner
    WHERE left(h.course_id, 9) = 'personal:' AND NOT EXISTS (
        SELECT 1 FROM personal_course_aliases a WHERE a.owner = h.owner AND a.legacy_id = h.course_id
    )
), course_directory AS (
    SELECT id, name FROM visible
    UNION
    SELECT id, name FROM owned_courses
    UNION
    SELECT id, min(name) FROM legacy_courses GROUP BY id
)"""

COURSE_FOR_VIEWER = """COALESCE((
    SELECT 'subject:' || a.subject_id::text FROM personal_course_aliases a
    JOIN viewer v ON v.owner = a.owner WHERE a.legacy_id = %s
), %s)"""

SCHEDULE_ROWS = PERSONAL_CTE + """, lessons AS (
    SELECT 'catalog:' || l.id AS id, 0::bigint AS revision, c.id AS course_id, c.name AS course,
           l.group_code, l.topic, l.kind, l.room, l.starts_at, l.ends_at
    FROM visible c JOIN catalog_lessons l ON l.course_id = c.id
    WHERE NOT EXISTS (SELECT 1 FROM calendar_edits e JOIN viewer v ON e.owner = v.owner
                      WHERE e.source_lesson_id = l.id)
    UNION ALL
    SELECT id, revision, course_id, course, group_code, topic, kind, room, starts_at, ends_at FROM personal
)
SELECT id, revision, course_id, course, group_code AS "group", topic, kind, room, starts_at AS start, ends_at AS "end"
FROM lessons l """
