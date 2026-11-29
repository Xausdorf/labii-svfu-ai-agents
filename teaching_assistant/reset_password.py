"""Установить новый пароль преподавателя и завершить его сессии."""

import argparse
import sys
from getpass import getpass

from .accounts import AccountError, AccountStore
from .db import database_url


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("login", help="логин подтверждённого владельца")
    args = parser.parse_args()
    if not sys.stdin.isatty():
        parser.exit(1, "Запустите команду в интерактивном терминале.\n")
    password = getpass("Новый пароль: ")
    if password != getpass("Повторите новый пароль: "):
        parser.exit(1, "Введённые пароли различаются.\n")
    try:
        AccountStore(database_url()).reset_password(args.login, password)
    except AccountError as error:
        parser.exit(1, f"{error}\n")
    print("Пароль изменён. Для входа на каждом устройстве потребуется новый пароль.")


if __name__ == "__main__":
    main()
