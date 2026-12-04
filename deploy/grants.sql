REVOKE ALL ON DATABASE teaching_assistant FROM PUBLIC;
GRANT CONNECT ON DATABASE teaching_assistant TO ta_app;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO ta_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON profiles, sessions, subjects, chats, deleted_chats TO ta_app;
GRANT SELECT ON demo_accounts TO ta_app;
GRANT USAGE ON SEQUENCE subjects_position_seq TO ta_app;
GRANT SELECT, INSERT, UPDATE ON calendar_edits TO ta_app;
GRANT SELECT, INSERT ON personal_course_aliases TO ta_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON teacher_memories TO ta_app;
GRANT SELECT, INSERT, UPDATE ON presentation_chats TO ta_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON homework_assignments TO ta_app;
GRANT SELECT, INSERT, UPDATE ON homework_reviews TO ta_app;
GRANT SELECT, INSERT, UPDATE ON homework_submission_links TO ta_app;
GRANT SELECT, INSERT ON course_material_uploads, course_material_revisions TO ta_app;
GRANT SELECT ON catalog_courses, catalog_groups, catalog_course_groups, catalog_course_access,
    catalog_lessons, catalog_documents, catalog_sections TO ta_app;
