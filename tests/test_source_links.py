import json
import unittest
from unittest.mock import patch

from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR
from teaching_assistant.local_model import LocalModel
from teaching_assistant.web import ask


CATALOG = Catalog(DATA_DIR, {"db", "analytics"})
PRACTICUM_LINK = "/api/materials?source=db%2Fpracticum%23practice-4"


def chat(answer, *, search=True):
    model = LocalModel("fixture-model")
    lookup = {"id": "search", "type": "function", "function": {"name": "search_course", "arguments": json.dumps({
        "course_id": "db", "query": "JOIN",
    })}}
    responses = ([{"content": None, "tool_calls": [lookup]}] if search else []) + [{"content": answer}]
    with patch.object(model, "complete", side_effect=responses):
        return ask(CATALOG, {"question": "Какие ссылки подтверждают ответ?"}, model, origin="https://teacher.example")


class SourceLinksTests(unittest.TestCase):
    def test_web_cites_named_retrieved_material_and_strips_unverified_destinations(self):
        result = chat(
            "В документе «практикум по базам данных» используйте раздел **Практика 4**.\n"
            "[Придуманный раздел](/api/materials?source=db%2Ffake) · "
            "[Другой курс](https://materials.example.invalid/analytics/guide#topic-4) · "
            "[Ложная ссылка](https://teacher.example/api/materials?source=db%2Fsecret) · "
            "[Справка](https://external.example/api/materials?source=public)"
        )
        self.assertIn(f"[Практикум по базам данных, Практика 4]({PRACTICUM_LINK})", result["answer"])
        self.assertIn("Придуманный раздел · Другой курс · Ложная ссылка", result["answer"])
        self.assertIn("[Справка](https://external.example/api/materials?source=public)", result["answer"])
        self.assertEqual(result["answer"].count("/api/materials?source="), 2)
        self.assertNotIn("materials.example.invalid", result["answer"])
        self.assertEqual([item["source_id"] for item in result["sources"]], ["db/practicum#practice-4"])

    def test_web_rebuilds_explicit_retrieved_links_and_deduplicates(self):
        result = chat(
            "[Действующие требования](https://materials.example.invalid/db/practicum#practice-4)\n"
            "[Проверить](/api/materials?source=db%2Fpracticum%23practice-4&extra=1)"
        )
        self.assertIn("Действующие требования\nПроверить", result["answer"])
        self.assertEqual(result["answer"].count(PRACTICUM_LINK), 1)
        self.assertNotIn("materials.example.invalid", result["answer"])
        self.assertNotIn("extra=1", result["answer"])

    def test_web_keeps_protected_content_literal_and_uncited(self):
        raw = "[раздел](https://materials.example.invalid/db/practicum#practice-4)"
        answer = (
            f"Пример Markdown: `{raw}`.\n\n"
            f"```text\n{raw}\n```\n\n"
            f"> ~~~md\n> {raw}\n> ~~~\n\n"
            f"\\[\n{raw}\n\\]\n\n"
            f"Также \\({raw}\\), $x={raw}$ и $$x={raw}$$.\n\n"
            f"SELECT '{raw}';\n\n"
            "Адрес как текст: https://materials.example.invalid/db/practicum#practice-4"
        )
        self.assertEqual(chat(answer)["answer"], answer)

    def test_web_does_not_infer_a_citation_from_a_partial_section_name(self):
        answer = "Документ «Практикум по базам данных», раздел «Практика 40»."
        result = chat(answer)
        self.assertEqual(result["answer"], answer)
        self.assertEqual([item["source_id"] for item in result["sources"]], ["db/practicum#practice-4"])

    def test_nested_unfinished_fence_stops_at_end_of_container(self):
        link = "[Выдуманная ссылка](/api/materials?source=db%2Ffake)"
        for literal in (f"> ```\n> {link}", f"- ```\n  {link}", f"- Пункт\n  ```\n  {link}"):
            with self.subTest(literal=literal):
                self.assertEqual(chat(f"{literal}\n\n{link}", search=False)["answer"],
                                 f"{literal}\n\nВыдуманная ссылка")

    def test_stripping_a_nested_link_does_not_expose_another_internal_link(self):
        answer = "[[Первый](/api/materials?source=db%2Ffake)](/api/materials?source=db%2Falso-fake)"
        self.assertEqual(chat(answer, search=False)["answer"], "Первый")

    def test_sql_block_stops_at_divider_and_keeps_real_links_eligible(self):
        answer = "SELECT 'текст'\n---\n[Выдуманная ссылка](/api/materials?source=db%2Ffake)"
        self.assertEqual(chat(answer, search=False)["answer"], "SELECT 'текст'\n---\nВыдуманная ссылка")

    def test_unmatched_inline_ticks_do_not_hide_links_across_markdown_blocks(self):
        for start in ("\n", "# "):
            with self.subTest(start=start):
                content = f"Пример `кода\n{start}{{label}}\nДругая ` кавычка"
                link = "[Выдуманная ссылка](/api/materials?source=db%2Ffake)"
                self.assertEqual(chat(content.format(label=link), search=False)["answer"],
                                 content.format(label="Выдуманная ссылка"))

    def test_sql_block_stops_at_a_markdown_table(self):
        answer = "SELECT first\nПоле | [Выдуманная ссылка](/api/materials?source=db%2Ffake)\n--- | ---"
        self.assertEqual(chat(answer, search=False)["answer"], "SELECT first\nПоле | Выдуманная ссылка\n--- | ---")

    def test_sql_block_preserves_non_table_with_mismatched_columns(self):
        answer = "SELECT first\nПоле | другое | [пример](/api/materials?source=db%2Ffake)\n--- | ---"
        self.assertEqual(chat(answer, search=False)["answer"], answer)

    def test_sql_bitwise_pipe_does_not_end_the_code_block(self):
        answer = "SELECT first\n| second [пример](/api/materials?source=db%2Ffake)"
        self.assertEqual(chat(answer, search=False)["answer"], answer)

    def test_normalizes_browser_origin_and_dot_segments_before_approving_links(self):
        for url in ("https:////teacher.example/course/%2e%2e/api/materials?source=db%2Ffake",
                    "https://%74eacher.example/api/materials?source=db%2Ffake"):
            with self.subTest(url=url):
                self.assertEqual(chat(f"[Выдуманная ссылка]({url})", search=False)["answer"], "Выдуманная ссылка")

    def test_web_rejects_internal_links_without_current_turn_search_evidence(self):
        answer = f"[Ссылка на учебный раздел]({PRACTICUM_LINK})"
        self.assertEqual(chat(answer, search=False)["answer"], "Ссылка на учебный раздел")


if __name__ == "__main__":
    unittest.main()
