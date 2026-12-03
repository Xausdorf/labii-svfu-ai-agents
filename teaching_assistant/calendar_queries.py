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
PERSONAL_CTE = """, personal AS (
    SELECT e.id, e.revision, COALESCE(c.id, 'personal:' || e.course_name) AS course_id,
           e.course_name AS course, e.group_code, e.topic, e.kind, e.room, e.starts_at, e.ends_at
    FROM calendar_edits e JOIN viewer v ON v.owner = e.owner
    LEFT JOIN visible c ON c.id = e.linked_course_id
    LEFT JOIN catalog_lessons source ON source.id = e.source_lesson_id
    WHERE NOT e.deleted AND (source.id IS NULL OR source.course_id IN (SELECT id FROM visible)
        OR EXISTS (SELECT 1 FROM catalog_courses prior WHERE prior.id=source.course_id AND prior.public_demo))
)"""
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
