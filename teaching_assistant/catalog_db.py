"""Каталог PostgreSQL и однократная загрузка синтетического расписания и материалов."""

import argparse
import json
from datetime import date
from pathlib import Path

import psycopg

from .account_errors import AccountError
from .accounts import session_key
from .calendar_queries import COURSE_DIRECTORY, COURSE_FOR_VIEWER, SCHEDULE_ROWS, VISIBLE_COURSES
from .course_materials import CURRENT_MATERIAL_SOURCES, MATERIAL_SOURCES, label_material_source
from .courses import (CourseCatalog, YAKUTSK, _lesson_time, fragment_matches, matching_fragments,
                      material_topic_terms, schedule_filters, search_terms)
from .db import connect, database_url
from .memory import MAX_SCOPE_NOTES, memory_subject


# A revoked/expired session also loses access during a multi-step model request.
_VISIBLE = """WITH viewer AS (
    SELECT owner FROM sessions WHERE token_hash = %s AND expires > CURRENT_TIMESTAMP
), """ + VISIBLE_COURSES

class PostgresCatalog(CourseCatalog):
    def __init__(self, dsn: str, token: str | None = None):
        self.dsn = dsn
        self.token_hash = session_key(token)

    def _read(self, query: str, params=()) -> list[dict]:
        try:
            with connect(self.dsn) as db:
                return db.execute(_VISIBLE + query, (self.token_hash, *params)).fetchall()
        except psycopg.Error as error:
            raise OSError("Учебные данные сейчас недоступны.") from error

    def list_courses(self) -> list[dict[str, str]]:
        return self._read(COURSE_DIRECTORY + """, course_groups AS (
                SELECT c.id AS course_id, g.group_code FROM visible c
                    JOIN catalog_course_groups g ON g.course_id = c.id
                UNION
                SELECT course_id, group_code FROM personal WHERE group_code <> ''
            )
            SELECT c.id, c.name, COALESCE(g.group_code, '') AS "group"
            FROM course_directory c LEFT JOIN course_groups g ON g.course_id = c.id
            ORDER BY c.id, "group"
        """)

    def calendar_display_name(self, expected_owner: str | None) -> str:
        rows = self._read(" SELECT p.id, p.display_name FROM viewer v JOIN profiles p ON p.id=v.owner")
        if not rows or rows[0]["id"] != expected_owner:
            raise AccountError("Активный профиль изменился. Обновите страницу.", 409, "account_changed")
        return rows[0]["display_name"]

    def request_profile(self, expected_owner: str | None = None) -> dict[str, bool]:
        rows = self._read("""SELECT v.owner, p.login IS NULL AS guest,
            EXISTS (SELECT 1 FROM demo_accounts d WHERE d.profile_id=v.owner) AS demo
            FROM viewer v JOIN profiles p ON p.id=v.owner""")
        if expected_owner is not None and (not rows or rows[0]["owner"] != expected_owner):
            raise AccountError("Активный профиль изменился. Обновите страницу.", 409, "account_changed")
        if not rows:
            return {"guest": True, "demo": False}
        return {"guest": rows[0]["guest"], "demo": rows[0]["demo"]}

    def memory_context(self, subject_id=None, expected_owner=None) -> list[dict]:
        """Read only current-session notes applicable to this subject, specific notes first."""
        if self.token_hash is None and expected_owner is None:
            return []
        subject = memory_subject(subject_id)
        rows = self._read("""
            SELECT v.owner, m.id::text, m.note AS text, m.subject_id::text AS "subjectId"
            FROM viewer v LEFT JOIN teacher_memories m ON m.owner=v.owner AND m.fact_key IS NOT NULL
                AND (m.subject_id IS NULL OR m.subject_id=%s::uuid)
            ORDER BY m.subject_id IS NULL, m.observed_at DESC, m.fact_key
            LIMIT %s
        """, (subject, 2 * MAX_SCOPE_NOTES))
        if expected_owner is not None and (not rows or rows[0]["owner"] != expected_owner):
            raise AccountError("Активный профиль изменился. Обновите страницу.", 409, "account_changed")
        return [{key: row[key] for key in ("id", "text", "subjectId")} for row in rows if row["id"] is not None]

    def list_materials(self) -> list[dict[str, str]]:
        rows = self._read(CURRENT_MATERIAL_SOURCES + """
            SELECT source_id, document, section, text, course_id, uploaded, starts_document
            FROM material_sources ORDER BY course_id, source_id
        """)
        return [label_material_source(row) for row in rows]

    def has_active_session(self) -> bool:
        return bool(self._read("SELECT 1 FROM viewer"))

    def get_source(self, source_id: str) -> dict[str, str] | None:
        rows = self._read(MATERIAL_SOURCES + """
            SELECT source_id, document, section, text, course_id, uploaded, starts_document
            FROM material_sources WHERE source_id=%s
        """, (source_id,))
        return label_material_source(rows[0]) if rows else None

    def has_visible_sources(self, source_ids) -> bool:
        rows = self._read(MATERIAL_SOURCES + " SELECT source_id FROM material_sources WHERE source_id=ANY(%s)",
                          (list(source_ids),))
        return {row["source_id"] for row in rows}.issuperset(source_ids)

    def subject_material_course(self, subject_id) -> str | None:
        course = self.subject_course(subject_id)
        if course is None:
            return None
        rows = self._read(CURRENT_MATERIAL_SOURCES + " SELECT course_id FROM material_sources WHERE course_id=%s LIMIT 1",
                          (course,))
        return rows[0]["course_id"] if rows else None

    def subject_course(self, subject_id) -> str | None:
        subject = memory_subject(subject_id)
        if subject is None:
            return None
        rows = self._read(" SELECT 'subject:' || s.id::text AS id FROM subjects s JOIN viewer v ON s.owner=v.owner"
                          " WHERE s.id=%s", (subject,))
        return rows[0]["id"] if rows else None

    def canonical_course(self, course_id) -> str | None:
        if not isinstance(course_id, str) or not course_id.strip():
            return None
        rows = self._read(COURSE_DIRECTORY + " SELECT id FROM course_directory WHERE id=" + COURSE_FOR_VIEWER,
                          (course_id, course_id))
        return rows[0]["id"] if rows else None

    def search_course(self, *, course_id: str, query: str) -> list[dict[str, str]]:
        if not isinstance(course_id, str) or not course_id.strip():
            raise ValueError("Курс недоступен.")
        terms = search_terms(query)
        # Keep a row for a visible course with no materials so it differs from an inaccessible course.
        rows = self._read(CURRENT_MATERIAL_SOURCES + """
            SELECT f.source_id, f.document, f.section, f.text, f.uploaded, f.starts_document FROM material_courses c
            LEFT JOIN material_sources f ON f.course_id=c.id
            WHERE c.id=""" + COURSE_FOR_VIEWER + " ORDER BY f.uploaded, f.source_id", (course_id, course_id))
        if not rows:
            raise ValueError("Курс недоступен.")
        found = matching_fragments((row for row in rows if row["source_id"] is not None), terms)
        curated = [row for row in found if row["uploaded"] is False]
        private = [row for row in found if row["uploaded"] is True]
        return [label_material_source(row) for row in curated + private[:6]]

    def matching_material_courses(self, query: str) -> list[dict[str, str]]:
        # A C-locale PostgreSQL cluster does not casefold Cyrillic. Share search_course's Unicode matching.
        terms = material_topic_terms(search_terms(query))
        matches = {}
        with connect(self.dsn) as db, db.cursor(name="material_candidates") as cursor:
            cursor.itersize = 64
            cursor.execute(_VISIBLE + CURRENT_MATERIAL_SOURCES + """
                SELECT c.id, c.name, f.document, f.section, f.text
                FROM material_courses c JOIN material_sources f ON f.course_id=c.id ORDER BY c.name, c.id
            """, (self.token_hash,))
            for row in cursor:
                if row["id"] not in matches and fragment_matches(row, terms):
                    matches[row["id"]] = row["name"]
        return [{"id": key, "name": name} for key, name in matches.items()]

    def _lessons(self, condition, params, course_id, group, *, nearest=False):
        course_id, group = schedule_filters(course_id, group)
        if course_id is not None:
            condition += " AND l.course_id = " + COURSE_FOR_VIEWER
            params.extend((course_id, course_id))
        if group is not None:
            # Use Unicode casing even when the database was initialized with LC_CTYPE=C.
            condition += ' AND lower(l.group_code COLLATE pg_catalog."und-x-icu") = lower(%s COLLATE pg_catalog."und-x-icu")'
            params.append(group)
        order = " ORDER BY l.starts_at FETCH FIRST 1 ROW WITH TIES" if nearest else " ORDER BY l.starts_at, l.id"
        rows = self._read(SCHEDULE_ROWS + " WHERE " + condition + order, params)
        for row in rows:
            for key in ("start", "end"):
                row[key] = row[key].astimezone(YAKUTSK).isoformat()
        return rows

    def schedule_between(self, start: date, end: date, *, course_id=None, group=None) -> list[dict[str, str]]:
        return self._lessons("""
            l.ends_at > (%s::date::timestamp AT TIME ZONE INTERVAL '+09:00')
            AND l.starts_at < ((%s::date + 1)::timestamp AT TIME ZONE INTERVAL '+09:00')
        """, [start, end], course_id, group)

    def get_next_lesson(self, *, after: str, group=None, course_id=None) -> list[dict[str, str]]:
        try:
            reference = _lesson_time(after)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("Укажите дату и время со смещением UTC.") from None
        return self._lessons("l.starts_at >= %s", [reference], course_id, group, nearest=True)


def seed_demo(dsn: str) -> None:
    with connect(dsn) as db:
        seed_catalog_examples(db)


def seed_catalog_examples(db) -> None:
    data_dir = Path(__file__).resolve().parents[1] / "demo"
    lessons = json.loads((data_dir / "schedule.json").read_text(encoding="utf-8"))
    materials = json.loads((data_dir / "materials.json").read_text(encoding="utf-8"))
    courses = {row["course_id"]: row["course"] for row in lessons}
    for course_id, name in courses.items():
        db.execute("""INSERT INTO catalog_courses(id, name, public_demo) VALUES (%s, %s, true)
                      ON CONFLICT (id) DO NOTHING""", (course_id, name))
        # A private course may already own a fixture identifier; never publish or modify it.
        course = db.execute("SELECT public_demo FROM catalog_courses WHERE id=%s FOR SHARE", (course_id,)).fetchone()
        if not course["public_demo"]:
            continue
        for row in (row for row in lessons if row["course_id"] == course_id):
            group = row["group"]
            db.execute("INSERT INTO catalog_groups(code) VALUES (%s) ON CONFLICT DO NOTHING", (group,))
            db.execute("INSERT INTO catalog_course_groups VALUES (%s, %s) ON CONFLICT DO NOTHING", (course_id, group))
            db.execute("""
                INSERT INTO catalog_lessons(seed_key, course_id, group_code, starts_at, ends_at, topic, kind, room)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (seed_key) DO NOTHING
            """, (f"{course_id}/{group}/{row['start']}", course_id, group, _lesson_time(row["start"]),
                  _lesson_time(row["end"]), row["topic"], row["kind"], row["room"]))
        for section in materials.get(course_id, []):
            doc_id = section["source_id"].split("#")[0]
            db.execute("""INSERT INTO catalog_documents(id, course_id, title) VALUES (%s, %s, %s)
                          ON CONFLICT (id) DO NOTHING""", (doc_id, course_id, section["document"]))
            db.execute("""
                INSERT INTO catalog_sections(source_id, document_id, heading, content)
                SELECT %s, id, %s, %s FROM catalog_documents WHERE id = %s AND course_id = %s
                ON CONFLICT (source_id) DO NOTHING
            """, (section["source_id"], section["section"], section["text"], doc_id, course_id))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["seed-demo"])
    parser.parse_args()
    seed_demo(database_url())
