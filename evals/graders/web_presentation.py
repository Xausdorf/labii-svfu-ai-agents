"""Reproduce the two JOIN results using the learner-visible data and queries in the downloaded deck."""

import re
from collections import Counter

from .sql_example import display_sql_cell, prepare_sql_example


def _query_variant(query):
    # Ignore quoted data and identifiers when inspecting SQL keywords.
    code = re.sub(r"""'(?:''|[^'])*'|"(?:""|[^"])*"|`[^`]*`|\[[^\]]*\]|--[^\n]*|/\*.*?\*/""", " ", query,
                  flags=re.S)
    joins = re.findall(r"\b(?:(INNER|LEFT|RIGHT|FULL|CROSS|NATURAL)(?:\s+OUTER)?\s+)?JOIN\b", code, re.I)
    assert len(joins) == 1 and joins[0].upper() in {"", "INNER", "LEFT"}, query
    assert not re.search(r"\bNATURAL\b", code, re.I), query
    # A window or subquery can sort internally without ordering the rows of the outer SELECT.
    while re.search(r"\([^()]*\)", code):
        code = re.sub(r"\([^()]*\)", " ", code)
    return (joins[0] or "INNER").casefold(), bool(re.search(r"\bORDER\s+BY\b", code, re.I))


def _cell_value(text):
    if len(text) >= 2 and text[0] == text[-1] == "'":
        return text[1:-1].replace("''", "'")
    if text == "NULL":
        return None
    if re.fullmatch(r"-?(?:0|[1-9]\d*)", text):
        return int(text)
    if re.fullmatch(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?", text):
        return float(text)
    return text


def check_join_example(deck):
    inputs, displayed, queries = {}, {}, {}
    example_code = []
    for slide in deck.slides:
        title = slide.shapes.title.text
        label = title.removesuffix(" · продолжение")
        query = re.fullmatch(r"Запрос (\d+)", label)
        if query or label == "Пример":
            blocks = [shape.text for shape in slide.shapes if shape.has_text_frame and any(
                run.font.name == "Courier New" for para in shape.text_frame.paragraphs for run in para.runs)]
            if query:
                assert len(blocks) == 1, title
                queries.setdefault(int(query[1]), []).append(blocks[0])
            else:
                example_code.extend(blocks)
            continue
        result = re.fullmatch(r"Результат (\d+)", label)
        source = re.fullmatch(r"Исходные данные · (.+)", label)
        if not (result or source):
            continue
        target, key = (displayed, int(result[1])) if result else (inputs, source[1])
        assert (key in target) == (title != label), title
        tables = [shape.table for shape in slide.shapes if shape.has_table]
        assert len(tables) == 1, title
        columns, *rows = [tuple(cell.text for cell in row.cells) for row in tables[0].rows]
        table = target.setdefault(key, {"columns": columns, "rows": []})
        assert table["columns"] == columns, title
        table["rows"].extend(rows)

    assert len(inputs) >= 2, "В скачанном примере нужны строки обеих исходных таблиц"
    assert displayed.keys() == {1, 2}, displayed.keys()
    if example_code:
        sql = "\n".join(example_code)
    else:
        assert queries.keys() == displayed.keys(), queries.keys()
        sql = "\n".join("\n".join(queries[i]).rstrip().removesuffix(";") + ";" for i in sorted(queries))
    data = [{"name": name, "columns": list(table["columns"]),
             "rows": [[_cell_value(cell) for cell in row] for row in table["rows"]]} for name, table in inputs.items()]
    verified = prepare_sql_example(sql, data)
    assert verified and len(verified.results) == 2, "Оба запроса должны выполняться на таблицах из PPTX"
    row_counts = {}
    for number, result in enumerate(verified.results, 1):
        variant, ordered = _query_variant(result.query)
        assert variant not in row_counts, result.query
        expected = [tuple(display_sql_cell(cell) for cell in row) for row in result.rows]
        shown = displayed[number]
        assert tuple(result.columns) == shown["columns"], (number, result.columns, shown["columns"])
        if ordered:
            assert expected == shown["rows"], (number, expected, shown["rows"])
        else:
            assert Counter(expected) == Counter(shown["rows"]), (number, expected, shown["rows"])
        row_counts[variant] = len(expected)
    assert 0 < row_counts["inner"] < row_counts["left"], row_counts
