"""Подготовить учётную запись жюри под ролью владельца базы."""

import os
import sys
from getpass import getpass
from uuid import uuid4

from psycopg.types.json import Jsonb

from .accounts import AccountError, DEMO_LOGIN, _PASSWORDS, _check_password
from .catalog_db import seed_catalog_examples
from .courses import Catalog
from .db import connect, database_url
from .demo import DATA_DIR, DEMO_DAY


PASSWORD_ENV = "TEACHING_ASSISTANT_DEMO_PASSWORD"


def provision_demo(dsn: str, password: str) -> bool:
    """Create the profile and example atomically. Repeated runs preserve jury edits."""
    encoded = _PASSWORDS.hash(_check_password(password))
    with connect(dsn) as db:
        profile = db.execute("""INSERT INTO profiles(id, login, display_name, password_hash)
            VALUES (%s, %s, 'Демо преподавателя', %s) ON CONFLICT (login) DO NOTHING RETURNING id""",
            (uuid4().hex, DEMO_LOGIN, encoded)).fetchone()
        if not profile:
            if db.execute("""SELECT 1 FROM profiles p JOIN demo_accounts d ON d.profile_id=p.id
                             WHERE p.login=%s""", (DEMO_LOGIN,)).fetchone():
                return False
            raise AccountError("Логин demo уже занят обычной учётной записью. Обратитесь к владельцу базы.")

        owner = profile["id"]
        db.execute("INSERT INTO demo_accounts(profile_id) VALUES (%s)", (owner,))
        seed_catalog_examples(db)
        question = "Что нужно сдать группе ИС-21 по SQL JOIN?"
        source = next(fragment for fragment in Catalog(DATA_DIR, {"db"}).list_materials()
                      if fragment["source_id"] == "db/practicum#practice-4")
        messages = [{"role": "user", "text": question},
                    {"role": "assistant", "question": question, "day": DEMO_DAY,
                     "text": source["text"], "sources": [source]}]
        db.execute("""INSERT INTO chats(id, owner, title, messages, updated_at, revision)
                      VALUES (%s, %s, 'Практика по SQL JOIN', %s, now(), 1)""",
                   (str(uuid4()), owner, Jsonb(messages)))
        return True


def main():
    password = os.environ.get(PASSWORD_ENV)
    if not password:
        if not sys.stdin.isatty():
            sys.exit(f"Укажите {PASSWORD_ENV} или запустите команду в интерактивном терминале.")
        password = getpass("Пароль демо-аккаунта: ")
        if password != getpass("Повторите пароль: "):
            sys.exit("Введённые пароли различаются.")
    try:
        created = provision_demo(database_url(), password)
    except AccountError as error:
        sys.exit(str(error))
    print("Учётная запись demo создана." if created else "Учётная запись demo уже подготовлена.")


if __name__ == "__main__":
    main()
