import unittest
from io import BytesIO

from pptx import Presentation
from pptx.util import Inches

from evals.graders.artifact_grader import readable_pptx
from teaching_assistant.presentation import PresentationError, presentation_tool
from teaching_assistant.sql_example import SqlExampleError, display_sql_cell, prepare_sql_example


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


class TeachingSqlTests(unittest.TestCase):
    def test_computed_results_replace_the_model_claim_for_all_matching_keys(self):
        data = [
            {"name": "students", "columns": ["id", "name"], "rows": [[1, "Анна"], [2, "Борис"], [3, "Вера"]]},
            {"name": "courses", "columns": ["title", "student_id"], "rows": [["SQL", 1], ["Алгоритмы", 2], ["SQL", 3]]},
        ]
        sql = "SELECT s.name, c.title FROM students s {} JOIN courses c ON s.id = c.student_id ORDER BY s.id;"
        deck = export(example="У Бориса NULL, а INNER JOIN возвращает только Анну и Веру.",
                      example_code=sql.format("INNER") + "\n" + sql.format("LEFT"), example_tables=data)
        tables = tables_in(deck)
        self.assertEqual(tables["Исходные данные · courses"][2], ("Алгоритмы", "2"))
        expected = [("name", "title"), ("Анна", "SQL"), ("Борис", "Алгоритмы"), ("Вера", "SQL")]
        self.assertEqual(tables["Результат 1"], expected)
        self.assertEqual(tables["Результат 2"], expected)
        self.assertFalse(any("У Бориса NULL" in shape.text for slide in deck.slides
                             for shape in slide.shapes if shape.has_text_frame))

    def test_group_average_and_empty_result_are_native_editable_tables(self):
        sql = ("SELECT room, ROUND(AVG(celsius), 1) AS average FROM readings GROUP BY room ORDER BY room;\n"
               "SELECT celsius FROM readings WHERE celsius > 35;")
        deck = export(example_code=sql, example_tables=INSTRUMENTS)
        tables = tables_in(deck)
        self.assertEqual(tables["Результат 1"], [("room", "average"), ("А", "15.0"), ("Б", "20.0")])
        self.assertEqual(tables["Результат 2"], [("celsius",)])
        self.assertTrue(any(shape.has_text_frame and shape.text == "0 строк" for slide in deck.slides for shape in slide.shapes))

    def test_quoted_data_remains_unambiguous_without_splitting_sql_literals(self):
        data = [{"name": "samples", "columns": ["value"], "rows": [[1], ["1"], [None], ["NULL"], ["'x'"], [""]]}]
        result = prepare_sql_example("SELECT value FROM samples; SELECT 'a;b' AS val; -- end", data)
        self.assertEqual([display_sql_cell(row[0]) for row in result.results[0].rows],
                         ["1", "'1'", "NULL", "'NULL'", "'''x'''", "''"])
        self.assertEqual(result.results[1].rows, (("a;b",),))
        cte = prepare_sql_example("WITH demo(x) AS (SELECT 2) SELECT 3*x AS y FROM demo")
        self.assertEqual(cte.results[0].rows, ((6,),))

    def test_large_result_repeats_headers_and_keeps_all_rows_across_slides(self):
        readings = [{"name": "readings", "columns": ["sample"], "rows": [[i] for i in range(5)]}]
        deck = export(example_code="SELECT sample FROM readings UNION ALL SELECT sample FROM readings", example_tables=readings)
        tables = tables_in(deck)
        first, second = tables["Результат 1"], tables["Результат 1 · продолжение"]
        self.assertEqual(first[0], second[0])
        self.assertEqual(first[1:] + second[1:], [(str(i),) for i in range(5)] * 2)

    def test_prose_and_other_languages_keep_their_examples(self):
        for code in (None, "```go\nselect { case <-done: return }\n```", "Select-Object -First 2",
                     "select x in x y; do echo x; done", "print(2+2)"):
            with self.subTest(code=code):
                deck = export(example="Select two colors from the palette.", example_code=code)
                self.assertIn("Пример", [slide.shapes.title.text for slide in deck.slides])
                self.assertFalse(tables_in(deck))

    def test_artifact_grader_accepts_both_editable_example_layouts(self):
        readings = [{"name": "readings", "columns": ["sample"], "rows": [[i] for i in range(5)]}]
        code = ("SELECT sample FROM readings UNION ALL SELECT sample FROM readings;\n"
                "SELECT sample FROM readings WHERE sample > 10;")
        for deck in (export(), export(example_code=code, example_tables=readings)):
            output = BytesIO()
            deck.save(output)
            self.assertTrue(readable_pptx(output.getvalue(), [SOURCE["source_id"]]))
            self.assertFalse(readable_pptx(output.getvalue(), ["lab/another-chapter"]))

    def test_artifact_grader_requires_native_tables_and_matching_editable_sql(self):
        code = "SELECT celsius FROM readings;"
        for title in ("Исходные данные · readings", "Запрос 1", "Результат 1", "Цели", "Задание"):
            with self.subTest(title=title):
                deck = export(example_code=code, example_tables=INSTRUMENTS)
                slide = next(slide for slide in deck.slides if slide.shapes.title.text == title)
                for shape in list(slide.shapes):
                    if shape.shape_id != slide.shapes.title.shape_id:
                        node = shape._element
                        node.getparent().remove(node)
                if title.startswith(("Исходные данные", "Результат", "Запрос")):
                    slide.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(2)).text = "Элемент примера"
                output = BytesIO()
                deck.save(output)
                self.assertFalse(readable_pptx(output.getvalue(), [SOURCE["source_id"]]))
        deck = export(example_code=code, example_tables=INSTRUMENTS)
        next(slide for slide in deck.slides if slide.shapes.title.text == "Результат 1").shapes.title.text = "Результат 2"
        output = BytesIO()
        deck.save(output)
        self.assertFalse(readable_pptx(output.getvalue(), [SOURCE["source_id"]]))

    def test_missing_data_bad_query_and_explicit_sql_get_actionable_validation(self):
        for sql, data, field in (
                ("SELECT room FROM missing;", None, "example_tables"),
                ("SELECT watts FROM readings;", INSTRUMENTS, "example_code"),
                ("SELECT room FROM readings; DELETE FROM readings", INSTRUMENTS, "example_code"),
                ("```sql\nCREATE TABLE readings (x); SELECT x FROM readings;\n```", None, "example_code"),
                ("SELECT room FROM readings", [{"name": "readings", "columns": ["room"], "rows": [["A", 0]]}], "example_tables"),
        ):
            with self.subTest(sql=sql), self.assertRaises(PresentationError) as caught:
                export(example_code=sql, example_tables=data)
            self.assertTrue(caught.exception.hint.startswith(field + ":"), caught.exception.hint)

    def test_read_only_and_bounded_to_the_teaching_data(self):
        for sql in ("SELECT name FROM sqlite_schema", "SELECT sqlite_version()", "SELECT randomblob(10)",
                    "SELECT a.room FROM readings a, readings b, readings c",
                    "SELECT 1; SELECT 2; SELECT 3; SELECT 4;"):
            with self.subTest(sql=sql), self.assertRaises(SqlExampleError):
                prepare_sql_example(sql, INSTRUMENTS)
