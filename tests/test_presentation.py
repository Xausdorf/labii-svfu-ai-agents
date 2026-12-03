import json
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

from pptx import Presentation

from teaching_assistant.courses import Catalog
from teaching_assistant.harness import Call, run
from teaching_assistant.local_model import LocalModel
from teaching_assistant.presentation import build_presentation, material_url
from teaching_assistant.web import Handler, PresentationDownloads, ask


CATALOG = Catalog(Path(__file__).resolve().parents[1] / "demo", {"db", "analytics"})
FIELDS = {
    "title": "SQL JOIN",
    "goals": "Сравнить INNER JOIN и LEFT JOIN",
    "explanation": "LEFT JOIN сохраняет строки левой таблицы без пары.",
    "example": "Для студента без оценки поле grade будет NULL.",
    "example_code": "SELECT s.id, g.grade\nFROM students s\nLEFT JOIN grades g ON s.id = g.student_id;",
    "exercise": "Выполните оба запроса и сдайте результаты в одном SQL-файле.",
    "source_ids": ["db/practicum#practice-4"],
}
TOOL_FIELDS = {**FIELDS, "example_tables": [
    {"name": "students", "columns": ["id"], "rows": [[1], [2]]},
    {"name": "grades", "columns": ["student_id", "grade"], "rows": [[1, 5]]},
]}


def tool_call(name, **arguments):
    return {"role": "assistant", "tool_calls": [{"id": name, "function": {
        "name": name, "arguments": json.dumps(arguments, ensure_ascii=False),
    }}]}


class PresentationTests(unittest.TestCase):
    def test_editable_deck_has_bounded_shapes_and_catalog_link(self):
        source = CATALOG.search_course(course_id="db", query="JOIN")[0]
        url = material_url("https://teacher.example", source["source_id"])
        args = {key: value for key, value in FIELDS.items() if key != "source_ids"}
        deck = Presentation(BytesIO(build_presentation(**args, sources=[(source, url)])))
        self.assertEqual([slide.shapes.title.text for slide in deck.slides],
                         ["SQL JOIN", "Цели", "Объяснение", "Пример", "Задание", "Источники"])
        self.assertEqual(deck.slide_width * 9, deck.slide_height * 16)
        links, text = {}, []
        for slide in deck.slides:
            boxes = []
            for shape in slide.shapes:
                self.assertGreaterEqual(shape.left, 0)
                self.assertLessEqual(shape.left + shape.width, deck.slide_width)
                self.assertLessEqual(shape.top + shape.height, deck.slide_height)
                if not shape.has_text_frame or not shape.text:
                    continue
                boxes.append(shape)
                text.append(shape.text)
                for paragraph in shape.text_frame.paragraphs:
                    for run in paragraph.runs:
                        if run.hyperlink.address:
                            links[run.text] = run.hyperlink.address
            for i, a in enumerate(boxes):
                for b in boxes[:i]:
                    self.assertTrue(a.left + a.width <= b.left or b.left + b.width <= a.left
                                    or a.top + a.height <= b.top or b.top + b.height <= a.top)
        self.assertIn(FIELDS["example_code"], text)
        self.assertEqual(links, {"Практикум по базам данных · Практика 4": url})
        self.assertIn("source=db%2Fpracticum%23practice-4", url)

    def example_deck(self, code, note=FIELDS["example"]):
        source = {"document": "Методичка по SQL", "section": "Текст документа"}
        args = {key: value for key, value in FIELDS.items() if key != "source_ids"}
        return Presentation(BytesIO(build_presentation(
            **{**args, "example_code": code, "example": note},
            sources=[(source, "https://teacher.example/materials")],
        )))

    def test_cover_uses_lesson_title_without_catalog_section(self):
        deck = self.example_deck(FIELDS["example_code"])
        self.assertEqual([shape.text for shape in deck.slides[0].shapes if shape.has_text_frame and shape.text],
                         ["SQL JOIN"])
        self.assertIn("Методичка по SQL · Текст документа",
                      [shape.text for shape in deck.slides[-1].shapes if shape.has_text_frame])

    def test_join_example_fits_on_one_slide_with_labeled_result(self):
        code = (
            "SELECT c.title, e.group_name\nFROM courses AS c\n"
            "INNER JOIN enrollments AS e ON e.course_id = c.id\nORDER BY c.id;\n\n"
            "SELECT c.title, e.group_name\nFROM courses AS c\n"
            "LEFT JOIN enrollments AS e ON e.course_id = c.id\nORDER BY c.id;"
        )
        note = ("В courses есть курс «Статистика» без записей в enrollments. INNER JOIN возвращает два курса, "
                "LEFT JOIN — три, включая «Статистику» с NULL в group_name.")
        deck = self.example_deck(code, note)
        examples = [slide for slide in deck.slides if slide.shapes.title.text.startswith("Пример")]
        self.assertEqual(len(examples), 1)
        content = [shape for shape in examples[0].shapes if shape.has_text_frame and shape.text]
        self.assertEqual([shape.text for shape in content], ["Пример", code, "Данные и результат", note])
        for before, after in zip(content, content[1:]):
            self.assertLessEqual(before.top + before.height, after.top)
        self.assertLessEqual(content[-1].top + content[-1].height, deck.slide_height)

    def test_long_join_example_splits_between_complete_queries(self):
        select = "SELECT c.title, e.group_name, c.id, e.course_id"
        common = ("FROM courses AS c\n{join} JOIN enrollments AS e\n"
                  "    ON e.course_id = c.id\nWHERE c.active = true\n"
                  "ORDER BY c.id\nLIMIT 10;")
        first = select + "\n" + common.format(join="INNER").replace("WHERE c.active = true\n", "")
        second = select + "\n" + common.format(join="LEFT").replace(
            "ORDER BY", "  AND c.archived = false\n  AND c.visible = true\nORDER BY"
        )
        deck = self.example_deck(first + "\n\n" + second)
        code_boxes = [shape.text for slide in deck.slides for shape in slide.shapes
                      if shape.has_text_frame and shape.text.startswith("SELECT ")]
        self.assertEqual(code_boxes, [first, second])

    def test_longer_query_stays_whole_when_it_fits_at_a_smaller_font(self):
        first = "SELECT\n" + ",\n".join(f"    column_{i}" for i in range(12)) + "\nFROM courses;"
        second = "SELECT id\nFROM enrollments;"
        deck = self.example_deck(first + "\n" + second)
        code_boxes = [shape.text for slide in deck.slides for shape in slide.shapes
                      if shape.has_text_frame and any(run.font.name == "Courier New"
                                                     for run in shape.text_frame.paragraphs[0].runs)]
        self.assertEqual(code_boxes, [first, second])

    def test_long_example_without_breaks_distributes_lines_across_slides(self):
        lines = [f"print(records[{i}].description, records[{i}].category, records[{i}].formatted_display_name)"
                 for i in range(11)]
        deck = self.example_deck("\n".join(lines))
        pages = [shape.text.splitlines() for slide in deck.slides for shape in slide.shapes
                 if shape.has_text_frame and shape.text.startswith("print(")]
        self.assertEqual([line for page in pages for line in page], lines)
        self.assertEqual(len(pages), 2)
        self.assertLessEqual(abs(len(pages[0]) - len(pages[1])), 2)

    def test_result_stays_readable_when_code_leaves_no_room_for_it(self):
        long_line = "print(records[i].description, records[i].category, records[i].formatted_name)"
        code = "\n".join([long_line] * 12 + ["print(i);"] * 4)
        note = "A" * 60 + "\nSecond line of explanation\nThird line of explanation"
        deck = self.example_deck(code, note)
        self.assertIn(note, [shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame])

    def test_short_result_stays_with_code_when_it_fits_at_a_smaller_font(self):
        long_line = "print(records[i].description, records[i].category, records[i].formatted_name)"
        code = "\n".join([long_line] * 4 + ["print(i);"] * 3)
        note = "В таблице есть две записи.\nЗапрос выводит обе."
        deck = self.example_deck(code, note)
        slide = next(slide for slide in deck.slides if slide.shapes.title.text == "Пример")
        self.assertIn(note, [shape.text for shape in slide.shapes if shape.has_text_frame])

    def test_invalid_tool_fields_give_repair_hint_without_writing_artifact(self):
        from teaching_assistant.presentation import presentation_tool

        artifacts, trace = [], []
        material = CATALOG.search_course(course_id="db", query="JOIN")[0]
        tool = presentation_tool(lambda: [material], "https://teacher.example", artifacts.append)
        bad_source = {**FIELDS, "source_ids": ["analytics/guide#topic-4"]}
        too_wide = {**FIELDS, "example_code": "W" * 180}

        def step(_question, _tools, observations):
            if len(observations) == 1:
                self.assertIn("source_ids", observations[-1].value["hint"])
            if len(observations) == 2:
                self.assertIn("example_code", observations[-1].value["hint"])
            return Call("export_presentation", (bad_source, too_wide)[len(observations)]) if len(observations) < 2 else "done"

        run("slides", step, [tool], on_trace=trace.append)
        self.assertEqual(artifacts, [])
        self.assertEqual([event["status"] for event in trace], ["invalid_presentation"] * 2)

    def test_web_chat_delivers_only_server_generated_attachment(self):
        from evals.adapters.dry_model import DryModel

        result = ask(CATALOG, {"question": "Сделай слайды PPTX по практике JOIN для ИС-21"},
                     DryModel(), origin="https://teacher.example", save_presentation=lambda content, ids: "/api/presentations/" + "a" * 32)
        self.assertEqual(result["presentation"], "/api/presentations/" + "a" * 32)
        self.assertEqual([x["tool"] for x in result["trace"]], ["get_schedule", "search_course", "export_presentation"])

        model = LocalModel("test")
        model.complete = lambda messages, tools: {"content": "Файл готов."}
        result = ask(CATALOG, {"question": "Привет"}, model)
        self.assertNotIn("presentation", result)

    def test_search_for_pptx_is_bound_to_the_lesson_course(self):
        model = LocalModel("test")
        model.complete = Mock(side_effect=[
            tool_call("get_schedule", day="2026-12-02", group="ПИ-22"),
            tool_call("search_course", course_id="analytics", query="JOIN"),
            tool_call("export_presentation", **TOOL_FIELDS),
        ])
        save = Mock(return_value="/api/presentations/" + "f" * 32)
        result = ask(CATALOG, {"question": "Сделай PPTX по JOIN для ИС-21"}, model, save_presentation=save)
        self.assertIn("presentation", result)
        self.assertEqual([source["course_id"] for source in result["sources"]], ["db"])
        self.assertEqual(save.call_args.args[1], FIELDS["source_ids"])

    def test_model_cannot_claim_export_before_file_exists(self):
        model = LocalModel("test")
        model.complete = Mock(side_effect=[
            tool_call("get_schedule", day="2026-12-02"),
            tool_call("search_course", course_id="db", query="JOIN"),
            {"content": "Презентация готова. Скачайте PPTX."},
            {"content": "Презентация готова. Скачайте PPTX."},
        ])
        save = Mock()
        result = ask(CATALOG, {"question": "Сделай PPTX по JOIN для ИС-21"}, model, save_presentation=save)
        self.assertNotIn("presentation", result)
        self.assertIn("Не удалось", result["answer"])
        save.assert_not_called()

    def test_followup_grounds_sources_before_exposing_export(self):
        model = LocalModel("test")
        plan = "План для ИС-21: сначала спрогнозировать результат для заказа №42, затем написать запросы."
        history = [{"role": "user", "content": plan}, {"role": "assistant", "content": "План принят."}]
        tool_names_and_calls = iter([
            (["get_schedule"], tool_call("get_schedule", day="2026-12-02")),
            (["search_course"], tool_call("search_course", course_id="db", query="JOIN")),
            (["export_presentation"], tool_call("export_presentation", **TOOL_FIELDS)),
        ])

        def complete(messages, tools):
            expected, response = next(tool_names_and_calls)
            self.assertEqual([tool["function"]["name"] for tool in tools], expected)
            self.assertIn(history[0], messages)
            return response

        model.complete = complete
        result = ask(CATALOG, {"question": "Сделай слайды к этой практике", "history": history},
                     model, save_presentation=Mock(return_value="/api/presentations/" + "f" * 32))
        self.assertIn("presentation", result)
        self.assertEqual([source["course_id"] for source in result["sources"]], ["db"])

    def test_slide_followup_only_uses_a_draft_from_the_current_lesson(self):
        stored = {"courseId": "db", "group": "ИС-21", "lessonId": "old-lesson", "body": "Правка преподавателя"}
        model = Mock()
        model.ask.return_value = {"answer": "Уточните тему.", "sources": []}
        for shown, expected in (("current-lesson", None), ("old-lesson", stored["body"])):
            with self.subTest(shown=shown):
                ask(CATALOG, {"question": "Сделай слайды к ней", "homeworkId": "draft",
                              "scheduleLesson": {"id": shown, "day": "2026-12-02"}},
                    model, load_assignment=Mock(return_value=stored), save_presentation=Mock())
                context = model.ask.call_args.kwargs
                self.assertEqual(context.get("lesson_draft", {}).get("body"), expected)

    def test_download_and_material_route_check_session_and_catalog(self):
        class DemoHandler(Handler):
            presentations = PresentationDownloads()

            def catalog(self):
                private = self.headers.get("Cookie") == "teacher"
                catalog = Catalog(CATALOG.data_dir, {"db"} if private else {"analytics"})
                catalog.token_hash = b"teacher" if private else b"other"
                catalog.has_active_session = lambda: self.headers.get("Cookie") == "teacher"
                return catalog

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), DemoHandler)
        worker = Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
        worker.start()
        self.addCleanup(server.server_close)
        self.addCleanup(worker.join)
        self.addCleanup(server.shutdown)

        def get(path, identity):
            connection = HTTPConnection("127.0.0.1", server.server_port, timeout=2)
            try:
                headers = {"Cookie": identity}
                if path.startswith("/api/materials?"):
                    headers["Sec-Fetch-Site"] = "cross-site"
                connection.request("GET", path, headers=headers)
                response = connection.getresponse()
                return response.status, response.headers, response.read()
            finally:
                connection.close()

        source = "db/practicum#practice-4"
        attachment = DemoHandler.presentations.save(b"teacher", b"pptx test bytes", [source])
        self.assertEqual(get(attachment, "other")[0], 404)
        status, headers, data = get(attachment, "teacher")
        self.assertEqual((status, data), (200, b"pptx test bytes"))
        self.assertEqual(headers["Content-Disposition"], 'attachment; filename="presentation.pptx"')
        material = "/api/materials?source=db%2Fpracticum%23practice-4"
        self.assertEqual(get(material, "other")[0], 404)
        status, _, data = get(material, "teacher")
        self.assertEqual(status, 200)
        self.assertIn("Практика 4".encode(), data)
