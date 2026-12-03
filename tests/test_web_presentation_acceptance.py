import unittest

from pptx import Presentation
from pptx.util import Inches

from evals.graders.web_presentation import _cell_value, _query_variant, check_join_example
from teaching_assistant.sql_example import display_sql_cell


def example_deck(*, incorrect=False, all_matched=False, reversed_sort=False):
    deck = Presentation()

    def slide(title):
        page = deck.slides.add_slide(deck.slide_layouts[5])
        page.shapes.title.text = title
        return page

    def table(title, columns, rows):
        values = [columns, *rows]
        shape = slide(title).shapes.add_table(len(values), len(columns), Inches(1), Inches(1), Inches(6), Inches(3))
        for i, row in enumerate(values):
            for j, value in enumerate(row):
                shape.table.cell(i, j).text = value

    table("Исходные данные · people", ["id", "name"], [["1", "Анна"], ["2", "Борис"]])
    groups = [["1", "А"]]
    if all_matched:
        groups.append(["2", "Б"])
    table("Исходные данные · teams", ["person_id", "team"], groups)
    for number, join in ((1, "INNER JOIN"), (2, "LEFT JOIN")):
        page = slide(f"Запрос {number}")
        frame = page.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(3)).text_frame
        run = frame.paragraphs[0].add_run()
        order = " ORDER BY p.id DESC" if reversed_sort else ""
        run.text = f"SELECT p.name, t.team FROM people p {join} teams t ON p.id = t.person_id{order};"
        run.font.name = "Courier New"
        result = [["Анна", "А"]]
        if all_matched or number == 2:
            result.append(["Борис", "Б" if all_matched or incorrect else "NULL"])
        table(f"Результат {number}", ["name", "team"], result)
    return deck


class DownloadedJoinExampleTest(unittest.TestCase):
    def test_slide_cells_preserve_the_sql_value_types(self):
        for value in (None, "NULL", "", "'Олег'", 1, "1", "001", "1e10", 1.2e-15, "Группа 2"):
            with self.subTest(value=value):
                reread = _cell_value(display_sql_cell(value))
                self.assertEqual(value, reread)
                self.assertIs(type(value), type(reread))

    def test_only_inner_or_left_join_and_explicit_order(self):
        self.assertEqual(_query_variant("SELECT 'LEFT JOIN' FROM a JOIN b USING (id) ORDER BY a.id"), ("inner", True))
        self.assertEqual(_query_variant("SELECT 'ORDER BY' FROM a LEFT OUTER JOIN b USING (id)"), ("left", False))
        self.assertEqual(_query_variant("SELECT row_number() OVER (ORDER BY a.id) FROM a JOIN b USING (id)"), ("inner", False))
        for kind in ("CROSS", "RIGHT", "FULL OUTER", "NATURAL", "NATURAL LEFT"):
            with self.subTest(kind=kind), self.assertRaises(AssertionError):
                _query_variant(f"SELECT * FROM a {kind} JOIN b")

    def test_checks_each_result_cell_using_data_from_the_slides(self):
        check_join_example(example_deck())
        with self.assertRaises(AssertionError):
            check_join_example(example_deck(incorrect=True))
        with self.assertRaises(AssertionError):
            check_join_example(example_deck(reversed_sort=True))

    def test_inputs_should_demonstrate_how_the_two_joins_differ(self):
        with self.assertRaises((AssertionError, ValueError)):
            check_join_example(example_deck(all_matched=True))
