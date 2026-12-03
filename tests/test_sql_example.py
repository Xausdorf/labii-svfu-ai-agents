import unittest
from io import BytesIO

from pptx import Presentation
from pptx.util import Inches

from evals.graders.artifact_grader import readable_pptx
from teaching_assistant.presentation import PresentationError, presentation_tool
from evals.graders.sql_example import SqlExampleError, display_sql_cell, prepare_sql_example


SOURCE = {"source_id": "lab/chapter", "document": "Методичка", "section": "Данные", "course_id": "lab"}
CONTENT = dict(title="Учебный пример", goals="Сравнить результаты", explanation="Разбор данных.",
               example="Результат из текста модели", exercise="Объясните результат.", source_ids=[SOURCE["source_id"]])
INSTRUMENTS = [{"name": "readings", "columns": ["room", "celsius"],
                "rows": [["А", 12], ["А", 18], ["Б", 20]]}]


def export(**overrides):
    files = []
    tool = presentation_tool(lambda: [SOURCE], "https://example.test", lambda content, _: files.append(content))
    tool.handler(**{**CONTENT, **overrides})
    return Presentation(BytesIO(files[0]))


def tables_in(deck):
    return {slide.shapes.title.text: [tuple(cell.text for cell in row.cells) for row in shape.table.rows]
            for slide in deck.slides for shape in slide.shapes if shape.has_table}


class PresentationTableTests(unittest.TestCase):
    def test_tables_keep_text_values_and_empty_tables(self):
        tables = [
            {"name": "Показания датчиков", "columns": ["Шифр", "Значение"], "rows": [["001", "NULL"], ["002", None]]},
            {"name": "Аномалии", "columns": ["Шифр"], "rows": []},
        ]
        deck = export(example="Обсудите исходные показания.", example_tables=tables)
        actual = tables_in(deck)
        self.assertEqual(actual["Показания датчиков"], [("Шифр", "Значение"), ("001", "NULL"), ("002", "")])
        self.assertEqual(actual["Аномалии"], [("Шифр",)])
        self.assertTrue(any(shape.has_text_frame and shape.text == "0 строк" for slide in deck.slides for shape in slide.shapes))

    def test_quoted_data_remains_unambiguous_without_splitting_sql_literals(self):
        data = [{"name": "samples", "columns": ["value"], "rows": [[1], ["1"], [None], ["NULL"], ["'x'"], [""]]}]
        result = prepare_sql_example("SELECT value FROM samples; SELECT 'a;b' AS val; -- end", data)
        self.assertEqual([display_sql_cell(row[0]) for row in result.results[0].rows],
                         ["1", "'1'", "NULL", "'NULL'", "'''x'''", "''"])
        self.assertEqual(result.results[1].rows, (("a;b",),))
        cte = prepare_sql_example("WITH demo(x) AS (SELECT 2) SELECT 3*x AS y FROM demo")
        self.assertEqual(cte.results[0].rows, ((6,),))

    def test_long_table_repeats_headers_and_keeps_all_rows_across_slides(self):
        rows = [[str(index)] for index in range(10)]
        deck = export(example_tables=[{"name": "Наблюдения", "columns": ["Значение"], "rows": rows}])
        tables = tables_in(deck)
        first, second = tables["Наблюдения"], tables["Наблюдения · продолжение"]
        self.assertEqual(first[0], second[0])
        self.assertEqual(first[1:] + second[1:], [tuple(row) for row in rows])

    def test_prose_and_other_languages_keep_their_examples(self):
        for code in (None, "```go\nselect { case <-done: return }\n```", "Select-Object -First 2",
                     "select x in x y; do echo x; done", "print(2+2)"):
            with self.subTest(code=code):
                deck = export(example="Select two colors from the palette.", example_code=code)
                self.assertIn("Пример", [slide.shapes.title.text for slide in deck.slides])
                self.assertFalse(tables_in(deck))

    def test_artifact_grader_accepts_editable_prose_code_and_table(self):
        for deck in (export(), export(example_code="print(17)", example_tables=INSTRUMENTS)):
            output = BytesIO()
            deck.save(output)
            self.assertTrue(readable_pptx(output.getvalue(), [SOURCE["source_id"]]))
            self.assertFalse(readable_pptx(output.getvalue(), ["lab/another-chapter"]))

    def test_rejects_table_rows_with_wrong_width_or_unsupported_cells(self):
        for rows in ([["А"]], [["А", {"value": 2}]], [["А", "строка\nв ячейке"]]):
            with self.subTest(rows=rows), self.assertRaises(PresentationError) as caught:
                export(example_tables=[{**INSTRUMENTS[0], "rows": rows}])
            self.assertTrue(caught.exception.hint.startswith("example_tables:"))

    def test_wide_table_name_reports_table_as_the_field_to_repair(self):
        with self.assertRaises(PresentationError) as caught:
            export(example_tables=[{**INSTRUMENTS[0], "name": "W" * 50}])
        self.assertTrue(caught.exception.hint.startswith("example_tables:"))

    def test_read_only_and_bounded_to_the_teaching_data(self):
        for sql in ("SELECT name FROM sqlite_schema", "SELECT sqlite_version()", "SELECT randomblob(10)",
                    "SELECT a.room FROM readings a, readings b, readings c",
                    "SELECT 1; SELECT 2; SELECT 3; SELECT 4;"):
            with self.subTest(sql=sql), self.assertRaises(SqlExampleError):
                prepare_sql_example(sql, INSTRUMENTS)
