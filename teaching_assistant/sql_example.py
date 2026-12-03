"""Compute teaching examples on small, model-supplied tables in a fresh SQLite database."""

import math
import re
import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from itertools import islice


MAX_TABLES, MAX_COLUMNS, MAX_INPUT_ROWS = 3, 5, 6
MAX_RESULTS, MAX_OUTPUT_ROWS, MAX_CELL = 3, 10, 48
MAX_CODE = 1000
IDENTIFIER = re.compile(r"[^\W\d]\w{0,23}\Z", re.UNICODE)
LEADING_COMMENTS = re.compile(r"\A(?:\s+|--[^\n]*(?:\n|\Z)|/\*.*?\*/)*", re.S)
READ_QUERY = re.compile(r"SELECT(?=\s+[^\s{]|\()|WITH\s+(?:RECURSIVE\s+)?(?:\w+|\"[^\"]+\"|\[[^\]]+\]|`[^`]+`)"
                        r"\s*(?:\([^)]*\)\s*)?AS\b", re.I)
SAFE_FUNCTIONS = frozenset("abs avg coalesce count dense_rank ifnull instr lag lead length lower ltrim max min "
                           "nullif rank replace round row_number rtrim substr substring sum total trim upper like glob".split())


class SqlExampleError(ValueError):
    def __init__(self, field, message):
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class ExampleTable:
    name: str
    columns: tuple
    rows: tuple


@dataclass(frozen=True)
class QueryResult:
    query: str
    columns: tuple
    rows: tuple


@dataclass(frozen=True)
class SqlExample:
    tables: tuple[ExampleTable, ...]
    results: tuple[QueryResult, ...]


def display_sql_cell(value):
    """Keep SQL NULL, numbers and text distinguishable in editable PowerPoint cells."""
    if value is None:
        return "NULL"
    if isinstance(value, str) and (value in {"", "NULL"} or re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?", value)
                                   or value.startswith("'") and value.endswith("'")):
        return "'" + value.replace("'", "''") + "'"
    return str(value)


def _short_text(value):
    return isinstance(value, str) and len(value) <= MAX_CELL and all(char.isprintable() for char in value)


def _cell(value):
    return (value is None or _short_text(value)
            or type(value) is int and -(2**63) <= value < 2**63
            or type(value) is float and math.isfinite(value))


def _identifier(name):
    return isinstance(name, str) and IDENTIFIER.fullmatch(name) and not name.lower().startswith("sqlite_")


def _read_tables(raw):
    if not isinstance(raw, list) or len(raw) > MAX_TABLES:
        raise SqlExampleError("example_tables", f"передай массив до {MAX_TABLES} таблиц")
    tables, seen = [], set()
    for entry in raw:
        if not isinstance(entry, dict):
            raise SqlExampleError("example_tables", "каждая таблица должна содержать name, columns и rows")
        name, columns, rows = (entry.get(field) for field in ("name", "columns", "rows"))
        if not _identifier(name) or name.casefold() in seen:
            raise SqlExampleError("example_tables", "нужно уникальное имя таблицы до 24 букв, цифр и подчёркиваний")
        seen.add(name.casefold())
        if (not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS
                or not all(_identifier(c) for c in columns) or len(set(c.casefold() for c in columns)) != len(columns)):
            raise SqlExampleError("example_tables", f"для {name} укажи до {MAX_COLUMNS} разных имён столбцов")
        if (not isinstance(rows, list) or len(rows) > MAX_INPUT_ROWS
                or any(not isinstance(row, list) or len(row) != len(columns) or not all(map(_cell, row)) for row in rows)):
            raise SqlExampleError("example_tables", f"для {name} передай до {MAX_INPUT_ROWS} строк в порядке columns, "
                                  f"со значениями null, числами или текстом до {MAX_CELL} символов")
        tables.append(ExampleTable(name, tuple(columns), tuple(map(tuple, rows))))
    return tuple(tables)


def _statements(code):
    statements, start = [], 0
    for match in re.finditer(";", code):
        part = code[start:match.end()]
        if sqlite3.complete_statement(part):
            statements.append(part.strip())
            start = match.end()
    tail = code[start:].strip()
    if LEADING_COMMENTS.sub("", tail):
        statements.append(tail)
    if (not 1 <= len(statements) <= MAX_RESULTS
            or not all(READ_QUERY.match(LEADING_COMMENTS.sub("", stmt)) for stmt in statements)):
        raise SqlExampleError("example_code", f"передай до {MAX_RESULTS} отдельных SELECT, разделённых точкой с запятой")
    return statements


def combine_selects(queries):
    """Serialize individually returned SELECTs without absorbing a query into a line comment."""
    if not isinstance(queries, list) or not 1 <= len(queries) <= MAX_RESULTS:
        return None
    statements = []
    for query in queries:
        if not isinstance(query, str) or not 0 < len(query) <= MAX_CODE:
            return None
        try:
            parts = _statements(query)
        except SqlExampleError:
            return None
        if len(parts) != 1:
            return None
        statement = parts[0]
        if not sqlite3.complete_statement(statement):
            compact = statement + ";"
            statement = compact if sqlite3.complete_statement(compact) else statement + "\n;"
            if not sqlite3.complete_statement(statement):
                return None
        statements.append(statement)
    return "\n".join(statements)


def _install_tables(connection, tables):
    connection.execute("PRAGMA temp_store=MEMORY")
    connection.execute("PRAGMA trusted_schema=OFF")
    for table in tables:
        columns = ", ".join(f'"{c}"' for c in table.columns)
        connection.execute(f'CREATE TABLE "{table.name}" ({columns})')
        placeholders = ", ".join("?" for _ in table.columns)
        connection.executemany(f'INSERT INTO "{table.name}" VALUES ({placeholders})', table.rows)
    connection.execute("PRAGMA query_only=ON")
    if hasattr(connection, "setconfig"):  # Python 3.12+ exposes SQLite's strict identifier mode.
        connection.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, False)
    names = {t.name for t in tables}

    def authorize(action, first, second, database, trigger):
        if action == sqlite3.SQLITE_SELECT:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_READ and first in names and database in {"main", None}:
            return sqlite3.SQLITE_OK
        if action == sqlite3.SQLITE_FUNCTION and second in SAFE_FUNCTIONS:
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    connection.set_authorizer(authorize)
    for limit, value in ((sqlite3.SQLITE_LIMIT_LENGTH, 4096), (sqlite3.SQLITE_LIMIT_SQL_LENGTH, 4096),
                         (sqlite3.SQLITE_LIMIT_COLUMN, 16), (sqlite3.SQLITE_LIMIT_EXPR_DEPTH, 24),
                         (sqlite3.SQLITE_LIMIT_COMPOUND_SELECT, 5), (sqlite3.SQLITE_LIMIT_ATTACHED, 0),
                         (sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 0),
                         (sqlite3.SQLITE_LIMIT_VDBE_OP, 2000)):
        connection.setlimit(limit, value)


def _compute(connection, statement):
    ticks = 0

    def interrupt():
        nonlocal ticks
        ticks += 1
        return ticks > 300

    connection.set_progress_handler(interrupt, 100)
    try:
        cursor = connection.execute(statement)
        columns = tuple(item[0] for item in cursor.description)
        rows = cursor.fetchmany(MAX_OUTPUT_ROWS + 1)
    except (sqlite3.Error, MemoryError) as error:
        # SQLite diagnostics concern only this isolated example. Never expose host paths.
        problem = str(error)[:100] if isinstance(error, sqlite3.Error) else "слишком сложный запрос"
        if problem.startswith("no such table: "):
            raise SqlExampleError("example_tables", f"{problem}. Укажи таблицу из запроса с полями name, columns, rows.") from None
        raise SqlExampleError("example_code", f"SQLite: {problem}. Сверь запрос с example_tables.") from None
    if len(columns) > MAX_COLUMNS or not all(_short_text(c) and c for c in columns):
        raise SqlExampleError("example_code", f"выбери до {MAX_COLUMNS} столбцов и задай короткие псевдонимы")
    if len(rows) > MAX_OUTPUT_ROWS or any(not all(map(_cell, row)) for row in rows):
        raise SqlExampleError("example_code", f"сократи результат до {MAX_OUTPUT_ROWS} коротких строк")
    return QueryResult(statement, columns, tuple(rows))


def _evaluate(tables, statements):
    with closing(sqlite3.connect(":memory:")) as connection:
        _install_tables(connection, tables)
        return SqlExample(tables, tuple(_compute(connection, statement) for statement in statements))


def suggest_comparison_edit(example, inner_indices, left_indices):
    """Find a one-cell illustration to offer the author. Never edit the submitted example."""
    def edits():
        for i, table in enumerate(example.tables):
            for r in reversed(range(len(table.rows))):
                row = table.rows[r]
                for c, old in enumerate(row):
                    options = dict.fromkeys(other[c] for other in table.rows if type(other[c]) is type(old))
                    for value in options:
                        if value != old:
                            yield i, r, c, value

    queries = [res.query for res in example.results]
    for i, r, c, value in islice(edits(), 64):
        table = example.tables[i]
        rows = list(table.rows)
        rows[r] = rows[r][:c] + (value,) + rows[r][c + 1:]
        tables = example.tables[:i] + (replace(table, rows=tuple(rows)),) + example.tables[i + 1:]
        try:
            results = _evaluate(tables, queries).results
        except SqlExampleError:
            continue
        # Preserve every existing inner-join result. Make the previously invisible outer row visible.
        if any(results[k].rows != example.results[k].rows for k in inner_indices):
            continue
        for inner in inner_indices:
            for left in left_indices:
                n, m = len(results[inner].rows), len(results[left].rows)
                if 0 < n < m:
                    return (f"Проверенный вариант для вымышленных данных: в таблице {table.name}, строка {r + 1}, "
                            f"столбец {table.columns[c]}, заменить {table.rows[r][c]!r} на {value!r}. "
                            f"Тогда INNER JOIN вернёт {n} строк, LEFT JOIN — {m}.")
    return ""


def prepare_sql_example(example_code, example_tables=None):
    """Return computed SELECT results; other programming languages keep their existing renderer."""
    code = example_code.strip() if isinstance(example_code, str) else ""
    if example_tables == []:
        example_tables = None
    fence = re.fullmatch(r"```([^\n]*)\n(.*)\n```", code, re.S)
    if fence and fence[1].strip().lower() not in {"", "sql", "sqlite", "sqlite3", "postgresql", "mysql", "tsql"}:
        if example_tables is None:
            return None
        raise SqlExampleError("example_code", "передай SQL SELECT для указанных таблиц")
    code = fence[2].strip() if fence else code
    if example_tables is None and re.match(r"select\s+\w+\s+in\s+[^\n]*;\s*do\b", code, re.I):
        return None
    explicit_sql = bool(fence and fence[1].strip())
    if not explicit_sql and not READ_QUERY.match(LEADING_COMMENTS.sub("", code)) and example_tables is None:
        return None
    if not code:
        raise SqlExampleError("example_code", "передай исполнимые SELECT для указанных входных таблиц")
    if len(code) > MAX_CODE or len(code.splitlines()) > 16:
        raise SqlExampleError("example_code", "передай до 16 строк SQL и 1000 символов")
    statements = _statements(code)
    tables = _read_tables([] if example_tables is None else example_tables)
    return _evaluate(tables, statements)
