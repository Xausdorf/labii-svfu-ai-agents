import json
import unittest
from base64 import b64encode
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from unittest.mock import Mock, patch
from uuid import uuid4

from pptx import Presentation

from teaching_assistant.contest_model import WORKSTATION_MODEL, AccountModels, ContestHTTPError
from teaching_assistant.courses import Catalog
from teaching_assistant.db import connect
from teaching_assistant.harness import Call, run
from teaching_assistant.local_model import LocalModel, LocalModelTimeout
from teaching_assistant.presentation import build_presentation, material_url
from teaching_assistant.web import Handler, PresentationDownloads, ask
from web_fixture import WebWorkflowTestCase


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
TOOL_FIELDS = {**FIELDS, "example_code": FIELDS["example_code"] + "\n" + FIELDS["example_code"].replace("LEFT JOIN", "JOIN"),
               "example_tables": [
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

    def test_long_first_exercise_step_gets_enough_room_beside_short_steps(self):
        steps = ["Подготовьте два запроса к одним и тем же таблицам: один с INNER JOIN, второй с LEFT JOIN. "
                 "Сдайте оба запроса в одном SQL-файле. В комментарии к каждому запросу укажите, какие строки "
                 "сохранились и почему результаты различаются.",
                 "Приложите исходные данные.", "Сравните результаты."]
        source, = CATALOG.search_course(course_id="db", query="JOIN")
        args = {k: v for k, v in FIELDS.items() if k != "source_ids"}
        deck = Presentation(BytesIO(build_presentation(**{**args, "exercise": "\n".join(steps)},
                                                      sources=[(source, "https://teacher.example/materials")])))
        slide = next(slide for slide in deck.slides if slide.shapes.title.text == "Задание")
        boxes = {shape.text: shape for shape in slide.shapes if shape.has_text_frame}
        self.assertGreater(boxes[steps[0]].height, boxes[steps[1]].height)
        for earlier, later in zip(steps, steps[1:]):
            self.assertLessEqual(boxes[earlier].top + boxes[earlier].height, boxes[later].top)
        self.assertLessEqual(boxes[steps[-1]].top + boxes[steps[-1]].height, deck.slide_height)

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

    def test_recovery_still_requires_input_tables_for_select(self):
        model = LocalModel("test")
        draft = {key: value for key, value in FIELDS.items() if key != "source_ids"}
        model.complete = Mock(side_effect=[
            tool_call("get_schedule", day="2026-12-02"),
            tool_call("search_course", course_id="db", query="JOIN"),
            tool_call("export_presentation", **FIELDS),
            {"content": json.dumps(draft, ensure_ascii=False)},
        ])
        save = Mock()
        result = ask(CATALOG, {"question": "Сделай PPTX по JOIN для ИС-21"}, model, save_presentation=save)

        self.assertTrue(model.complete.call_args.kwargs.get("json_mode"))
        self.assertEqual([step["status"] for step in result["trace"]],
                         ["ok", "ok", "invalid_presentation", "invalid_presentation"])
        self.assertNotIn("presentation", result)
        save.assert_not_called()

    def test_followup_repairs_missing_join_code_without_rewriting_the_deck(self):
        from evals.graders.web_presentation import check_join_example

        history = [{"role": "user", "content": "Подготовь практику по JOIN для ИС-21."},
                   {"role": "assistant", "content": "Сравним INNER JOIN и LEFT JOIN на одних таблицах."}]
        source_ids = TOOL_FIELDS["source_ids"]
        left, inner = TOOL_FIELDS["example_code"].split(";\n")
        queries = [left + " -- сохраняем строки без пары", inner]
        tables = TOOL_FIELDS["example_tables"]
        draft = {"courseId": "db", "group": "ИС-21", "sourceIds": source_ids,
                 "body": "Сравните, почему строки в результатах различаются."}

        for existing_tables in (True, False):
            with self.subTest(existing_tables=existing_tables):
                fields = {**FIELDS, "example": "Сравним строки результатов."}
                fields.pop("example_code")
                if existing_tables:
                    fields["example_tables"] = tables
                model = LocalModel("test")
                model.complete = Mock(side_effect=[
                    tool_call("search_course", course_id="db", query="JOIN"),
                    tool_call("export_presentation", **fields),
                    tool_call("repair_sql_example", queries=queries, title="Другая тема", source_ids=["unknown"],
                              example_tables=[] if existing_tables else tables),
                ])
                save = Mock(return_value="/api/presentations/" + "f" * 32)

                result = ask(CATALOG, {"question": "Сделай слайды к этой практике", "history": history,
                                       "homeworkId": "draft"}, model, load_assignment=lambda _: draft, save_presentation=save)

                self.assertIn("presentation", result)
                self.assertEqual([step["status"] for step in result["trace"]], ["ok", "invalid_presentation", "ok"])
                self.assertTrue(model.complete.call_args.kwargs["require_tool"])
                messages, tools = model.complete.call_args.args
                self.assertEqual([tool["function"]["name"] for tool in tools], ["repair_sql_example"])
                expected_fields = {"queries"} if existing_tables else {"queries", "example_tables"}
                self.assertEqual(set(tools[0]["function"]["parameters"]["properties"]), expected_fields)
                context = json.loads(messages[-1]["content"])
                self.assertIn("SELECT", context["error"])
                self.assertEqual(context["previous_tables"], tables if existing_tables else [])
                self.assertEqual(context["assignment"], draft["body"])
                content, saved_ids = save.call_args.args
                self.assertEqual(saved_ids, source_ids)
                deck = Presentation(BytesIO(content))
                self.assertEqual(deck.slides[0].shapes.title.text, fields["title"])
                check_join_example(deck)

    def test_sql_repair_still_requires_both_join_queries(self):
        fields = {key: value for key, value in TOOL_FIELDS.items() if key != "example_code"}
        model = LocalModel("test")
        model.complete = Mock(side_effect=[
            tool_call("get_schedule", day="2026-12-02"),
            tool_call("search_course", course_id="db", query="JOIN"),
            tool_call("export_presentation", **fields),
            tool_call("repair_sql_example", queries=[FIELDS["example_code"]]),
        ])
        save = Mock()

        result = ask(CATALOG, {"question": "Сделай PPTX по JOIN для ИС-21"}, model, save_presentation=save)

        self.assertNotIn("presentation", result)
        self.assertEqual([step["status"] for step in result["trace"]],
                         ["ok", "ok", "invalid_presentation", "invalid_presentation"])
        save.assert_not_called()

    def test_sql_repair_can_fix_newly_detected_invalid_tables_within_the_export_budget(self):
        queries = TOOL_FIELDS["example_code"].split(";\n")
        tables = TOOL_FIELDS["example_tables"]
        fields = {**FIELDS, "example_code": "", "example_tables": [tables[0], tables[0]]}
        model = LocalModel("test")
        model.complete = Mock(side_effect=[
            tool_call("get_schedule", day="2026-12-02"),
            tool_call("search_course", course_id="db", query="JOIN"),
            tool_call("export_presentation", **fields),
            tool_call("repair_sql_example", queries=queries),
            {"content": json.dumps({"example_tables": tables})},
        ])
        save = Mock(return_value="/api/presentations/" + "f" * 32)

        result = ask(CATALOG, {"question": "Сделай PPTX по JOIN для ИС-21"}, model, save_presentation=save)

        self.assertIn("presentation", result)
        self.assertEqual([step["status"] for step in result["trace"]],
                         ["ok", "ok", "invalid_presentation", "invalid_presentation", "ok"])
        self.assertEqual(save.call_args.args[1], fields["source_ids"])

    def test_export_transport_failures_are_reported_without_recovery(self):
        for error in (LocalModelTimeout("Время ожидания модели истекло"), ContestHTTPError(429)):
            with self.subTest(error=type(error).__name__):
                model = LocalModel("test")
                model.complete = Mock(side_effect=[tool_call("get_schedule", day="2026-12-02"),
                                                   tool_call("search_course", course_id="db", query="JOIN"), error])
                save = Mock()
                with self.assertRaises(type(error)):
                    ask(CATALOG, {"question": "Сделай PPTX по JOIN для ИС-21"}, model, save_presentation=save)
                self.assertEqual(model.complete.call_count, 3)
                save.assert_not_called()

    def test_table_repair_uses_the_original_queries_and_preserves_grounded_fields(self):
        from evals.graders.web_presentation import check_join_example

        model = LocalModel("test")
        incomplete = {key: value for key, value in TOOL_FIELDS.items() if key != "example_tables"}
        students, grades = TOOL_FIELDS["example_tables"]
        model.complete = Mock(side_effect=[
            tool_call("get_schedule", day="2026-12-02"),
            tool_call("search_course", course_id="db", query="JOIN"),
            tool_call("export_presentation", **incomplete),
            {"content": json.dumps({"example_tables": [students, {**grades, "rows": [[1, 5], [2, 4]]}]})},
            {"content": json.dumps({"example_tables": TOOL_FIELDS["example_tables"], "title": "Другая тема",
                                   "example_code": "SELECT 0", "source_ids": ["other/course"]})},
        ])
        save = Mock(return_value="/api/presentations/" + "f" * 32)
        result = ask(CATALOG, {"question": "Сделай слайды по JOIN для ИС-21"}, model, save_presentation=save)
        self.assertIn("presentation", result)
        self.assertEqual([step["status"] for step in result["trace"]],
                         ["ok", "ok", "invalid_presentation", "invalid_presentation", "ok"])
        repair_input = json.loads(model.complete.call_args.args[0][-1]["content"])
        self.assertEqual(repair_input["sql"], TOOL_FIELDS["example_code"])
        self.assertIn("INNER JOIN [2], LEFT JOIN [2]", repair_input["error"])
        content, ids = save.call_args.args
        self.assertEqual(ids, FIELDS["source_ids"])
        deck = Presentation(BytesIO(content))
        self.assertEqual(deck.slides[0].shapes.title.text, FIELDS["title"])
        check_join_example(deck)

    def test_explicit_same_result_lesson_keeps_the_matching_dataset(self):
        source, = CATALOG.search_course(course_id="db", query="JOIN")
        from teaching_assistant.presentation import presentation_tool

        students, grades = TOOL_FIELDS["example_tables"]
        rows = [students, {**grades, "rows": [[1, 3], [2, 4]]}]
        save = Mock()
        tool = presentation_tool(lambda: [source], "https://teacher.example", save,
                                 question="Покажи пример, когда результаты обоих запросов совпадают.")
        tool.handler(**{**TOOL_FIELDS, "example_tables": rows})
        save.assert_called_once()

    def test_diagnostic_accounts_for_where_and_asks_about_given_data(self):
        model = LocalModel("test")
        query = ("SELECT l.key, r.note FROM leases l LEFT JOIN receipts r ON r.ref = l.key "
                 "WHERE l.term >= '2040-04';")
        fields = {**TOOL_FIELDS, "example_code": query + "\n" + query.replace("LEFT JOIN", "JOIN").partition(" WHERE")[0],
                  "example_tables": [
                      {"name": "leases", "columns": ["key", "term"], "rows": [[11, "2040-04"], [12, "2040-02"]]},
                      {"name": "receipts", "columns": ["ref", "note"], "rows": [[11, "есть"]]},
                  ]}
        question = "Сделай слайды по JOIN для ИС-21. Строки даны в условии, сохрани все значения дословно."
        clarify = "Оба запроса вернули по одной строке. Можно показать отличие на дополнительном примере?"
        model.complete = Mock(side_effect=[
            tool_call("get_schedule", day="2026-12-02"), tool_call("search_course", course_id="db", query="JOIN"),
            tool_call("export_presentation", **fields), {"content": json.dumps({"clarification": clarify})},
        ])
        save = Mock()
        result = ask(CATALOG, {"question": question}, model, save_presentation=save)
        self.assertEqual(result["answer"], clarify)
        request = json.loads(model.complete.call_args.args[0][-1]["content"])
        self.assertIn("строка 2, столбец term", request["error"])
        self.assertIn("INNER JOIN вернёт 1 строк, LEFT JOIN — 2", request["error"])
        self.assertEqual(request["previous_tables"], fields["example_tables"])
        self.assertEqual(request["request"], question)
        save.assert_not_called()

    def test_text_repair_preserves_valid_generated_sql_and_sources(self):
        model = LocalModel("test")
        fields = {**TOOL_FIELDS, "exercise": "Прочитайте условие. " * 27}
        model.complete = Mock(side_effect=[
            tool_call("get_schedule", day="2026-12-02"), tool_call("search_course", course_id="db", query="JOIN"),
            tool_call("export_presentation", **fields),
            {"content": json.dumps({"exercise": TOOL_FIELDS["exercise"], "example_code": "SELECT 0",
                                   "example_tables": [], "source_ids": ["unknown"]})},
        ])
        save = Mock(return_value="/api/presentations/" + "f" * 32)
        result = ask(CATALOG, {"question": "Сделай слайды по JOIN для ИС-21"}, model, save_presentation=save)
        self.assertIn("presentation", result)
        self.assertEqual(save.call_args.args[1], fields["source_ids"])
        deck = Presentation(BytesIO(save.call_args.args[0]))
        from evals.graders.web_presentation import check_join_example
        check_join_example(deck)

    def test_conflicting_submission_formats_require_named_source_for_export(self):
        source, = CATALOG.search_course(course_id="db", query="JOIN")
        competing = {"source_id": "upload/alternate#1", "document": "Дополнение.md", "section": "Другой вариант",
                     "text": "Сдайте работу по JOIN в формате PDF."}
        search = tool_call("search_course", course_id="db", query="JOIN")
        second_search = tool_call("search_course", course_id="db", query="практика 4")["tool_calls"][0]
        second_search["id"] = "second-search"
        batch = {**search, "tool_calls": [*search["tool_calls"], second_search]}
        explicit = ", используй только «Практика 4»"
        for choice, request, observations in (("", search, [[source, competing]]),
                                               (explicit, search, [[source, competing]]),
                                               ("", batch, [[source, competing], [source]]),
                                               (explicit, batch, [[source, competing], [source]])):
            with self.subTest(choice=choice, searches=len(observations)):
                model = LocalModel("test")
                model.complete = Mock(side_effect=[tool_call("get_schedule", day="2026-12-02"),
                                                   request,
                                                   tool_call("export_presentation", **{
                                                       **TOOL_FIELDS, "source_ids": [competing["source_id"]],
                                                   })])
                save = Mock(return_value="/api/presentations/" + "f" * 32)
                with patch.object(CATALOG, "search_course", side_effect=observations):
                    result = ask(CATALOG, {"question": "Сделай PPTX по JOIN для ИС-21" + choice},
                                 model, save_presentation=save)

                if choice:
                    self.assertIn("presentation", result)
                    self.assertEqual(save.call_args.args[1], [source["source_id"]])
                    self.assertEqual([item["source_id"] for item in result["sources"]], [source["source_id"]])
                    messages = model.complete.call_args.args[0]
                    tool_results = {message["tool_call_id"]: json.loads(message["content"])
                                    for message in messages if message["role"] == "tool"}
                    self.assertTrue(all(tool_results[call["id"]] == [source] for call in request["tool_calls"]))
                else:
                    self.assertIn("Какой источник использовать", result["answer"])
                    self.assertIn(competing["document"], result["answer"])
                    self.assertIn("/api/materials?source=db%2Fpracticum%23practice-4", result["answer"])
                    self.assertNotIn("presentation", result)
                    self.assertEqual(model.complete.call_count, 2)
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

        def complete(messages, tools, **options):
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

    def test_slide_example_compares_the_queries_required_by_the_saved_assignment(self):
        from teaching_assistant.presentation import PresentationError, presentation_tool

        material = CATALOG.search_course(course_id="db", query="JOIN")[0]
        save = Mock()
        tool = presentation_tool(lambda: [material], "https://teacher.example", save,
                                 assignment_body="Сравните результаты на тех же двух таблицах.")
        with self.assertRaises(PresentationError) as incomplete:
            tool.handler(**{**TOOL_FIELDS, "example_code": FIELDS["example_code"]})
        self.assertIn("INNER JOIN", incomplete.exception.hint)
        save.assert_not_called()
        tool.handler(**TOOL_FIELDS)
        save.assert_called_once()

    def test_slide_followup_preserves_source_selected_for_the_assignment(self):
        source, = CATALOG.search_course(course_id="db", query="JOIN")
        competing = {**source, "source_id": "db/other#join", "text": "Сдайте работу в формате PDF."}
        draft = {"courseId": "db", "group": "ИС-21", "sourceIds": [source["source_id"]], "body": "Выполните практику."}
        model = LocalModel("test")
        model.complete = Mock(side_effect=[
            tool_call("search_course", course_id="db", query="JOIN"),
            tool_call("export_presentation", **TOOL_FIELDS),
        ])
        save = Mock(return_value="/api/presentations/" + "f" * 32)
        with patch.object(CATALOG, "search_course", return_value=[competing, source]):
            result = ask(CATALOG, {"question": "Сделай слайды к этой практике", "homeworkId": "draft"},
                         model, load_assignment=Mock(return_value=draft), save_presentation=save)
        self.assertIn("presentation", result)
        self.assertEqual([item["source_id"] for item in result["sources"]], draft["sourceIds"])
        self.assertEqual(save.call_args.args[1], draft["sourceIds"])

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


class UploadedPresentationRecoveryTests(WebWorkflowTestCase):
    def profile(self):
        _, account, headers = self.call("/api/account")
        session = {"Cookie": headers["Set-Cookie"].split(";")[0], "X-Account-Id": account["profile"]["id"]}
        status, result, headers = self.call("/api/account/register", {
            "login": "test-" + uuid4().hex, "password": "test fixture password", "displayName": "Преподаватель",
        }, session)
        self.assertEqual(status, 200, result)
        session["Cookie"] = headers["Set-Cookie"].split(";")[0]
        with connect(self.dsn) as db:
            db.execute("INSERT INTO catalog_course_access(course_id,profile_id) VALUES ('db',%s)", (session["X-Account-Id"],))
        return session

    def upload(self, session, filename, content):
        status, result, _ = self.call("/api/course-materials/upload", {
            "courseId": "db", "filename": filename, "content": b64encode(content.encode()).decode(),
        }, session)
        self.assertEqual(status, 200, result)
        return result["material"]["id"] + "#1"

    def download(self, path, session):
        connection = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            connection.request("GET", path, headers=session)
            response = connection.getresponse()
            return response.status, response.read()
        finally:
            connection.close()

    def test_selected_model_recovers_with_the_teachers_uploaded_material(self):
        teacher, colleague = self.profile(), self.profile()
        exercise = "Сравните результаты JOIN. Сдайте один SQL-файл. За сравнение — 4 балла."
        filename = "Журнал пропусков.md"
        source_id = self.upload(teacher, filename, f"# Журнал пропусков\n\nПрактика по JOIN. {exercise}")
        private_note = "Чужое внутреннее требование по журналу JOIN."
        self.upload(colleague, "Журнал коллеги.md", private_note)
        models = AccountModels("fixture", hosted_mode="local")
        self.enterContext(patch.object(self.server.RequestHandlerClass, "models", models))
        fields = {key: value for key, value in TOOL_FIELDS.items() if key != "source_ids"}
        draft = {**fields, "title": "SQL JOIN по журналу пропусков", "exercise": exercise}
        history = [{"role": "user", "content": "Для ИС-21 план по JOIN на примере журнала пропусков."},
                   {"role": "assistant", "content": "Сначала сравним данные для ученика без оценки."}]
        for question, dialogue, model_response, statuses in (
            ("Сделай PPTX по JOIN для ИС-21", [], {"content": "Презентация готова. Скачайте файл."}, ["ok"] * 3),
            ("Сделай слайды к этой практике", history,
             tool_call("export_presentation", **{**draft, "source_ids": [source_id], "example_tables": []}),
             ["ok", "ok", "invalid_presentation", "ok"]),
        ):
            with self.subTest(question=question), patch.object(models.local, "complete", side_effect=[
                tool_call("get_schedule", day="2026-12-02"),
                tool_call("search_course", course_id="db", query="журнал"),
                model_response,
                {"content": json.dumps(draft, ensure_ascii=False)},
            ]) as complete:
                status, result, _ = self.call("/api/ask", {
                    "question": question, "history": dialogue, "day": "2026-12-02", "model": WORKSTATION_MODEL,
                }, teacher)
                self.assertEqual(status, 200, result)
                self.assertIn("presentation", result)
                self.assertEqual([step["status"] for step in result["trace"]], statuses)
                self.assertEqual([source["source_id"] for source in result["sources"]], [source_id])
                self.assertEqual(complete.call_args.args[1], [])
                self.assertTrue(complete.call_args.kwargs["json_mode"])
                messages = complete.call_args.args[0]
                self.assertIn(exercise, messages[-1]["content"])
                for turn in dialogue:
                    self.assertIn(turn, messages)
                self.assertNotIn(private_note, str(complete.call_args_list))

                status, data = self.download(result["presentation"], teacher)
                self.assertEqual(status, 200)
                deck = Presentation(BytesIO(data))
                text = [shape.text for slide in deck.slides for shape in slide.shapes if shape.has_text_frame]
                self.assertIn(exercise, text)
                result_slide = next(slide for slide in deck.slides if slide.shapes.title.text == "Результат 1")
                result_table = next(shape.table for shape in result_slide.shapes if shape.has_table)
                self.assertEqual(result_table.cell(2, 1).text, "NULL")
                urls = [run.hyperlink.address for shape in deck.slides[-1].shapes if shape.has_text_frame
                        for paragraph in shape.text_frame.paragraphs for run in paragraph.runs if run.hyperlink.address]
                self.assertEqual(len(urls), 1)
                self.assertTrue(urls[0].endswith(material_url("", source_id)))
                self.assertEqual(self.download(result["presentation"], colleague)[0], 404)
