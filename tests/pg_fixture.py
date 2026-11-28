"""One disposable PostgreSQL schema per integration test."""

import os
from uuid import uuid4

from psycopg import sql
from psycopg.conninfo import make_conninfo

from teaching_assistant.db import connect


def isolated_database(test):
    base = os.environ.get("TEACHING_ASSISTANT_TEST_DATABASE_URL")
    if not base:
        test.skipTest("Укажите TEACHING_ASSISTANT_TEST_DATABASE_URL для тестов PostgreSQL.")
    schema = "test_" + uuid4().hex
    name = sql.Identifier(schema)
    with connect(base) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(name))

    def cleanup():
        with connect(base) as db:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(name))

    test.addCleanup(cleanup)
    return make_conninfo(base, options="-c search_path=" + schema)
