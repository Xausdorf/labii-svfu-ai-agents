ALTER TABLE teacher_memories
    ALTER COLUMN match_key DROP NOT NULL,
    ADD COLUMN fact_key varchar(120),
    ADD COLUMN observed_at timestamptz,
    ADD CONSTRAINT teacher_memories_origin CHECK (
        (match_key IS NOT NULL AND fact_key IS NULL AND observed_at IS NULL) OR
        (match_key IS NULL AND fact_key IS NOT NULL AND length(fact_key) > 0 AND observed_at IS NOT NULL)
    );

CREATE UNIQUE INDEX teacher_memories_subject_fact ON teacher_memories (owner, subject_id, fact_key)
    WHERE subject_id IS NOT NULL AND fact_key IS NOT NULL;
CREATE UNIQUE INDEX teacher_memories_profile_fact ON teacher_memories (owner, fact_key)
    WHERE subject_id IS NULL AND fact_key IS NOT NULL;
