import json
import unittest
from unittest.mock import patch

from teaching_assistant.courses import Catalog, course_tools
from teaching_assistant.demo import DATA_DIR, DEMO_DAY
from teaching_assistant.harness import Call, Tool, ToolSpec
from teaching_assistant.local_model import LocalModel, ModelDirectory
from teaching_assistant.memory_prompt import memory_context
from teaching_assistant.presentations import generate_presentation


CATALOG = Catalog(DATA_DIR, {"db", "analytics"})
NOTE = {"id": "private-id", "subjectId": "private-subject", "text": 'Примеры на «Python».\n"Код" в конце.'}


def tool_call(name, **arguments):
    return {"role": "assistant", "tool_calls": [{"id": name, "function": {
        "name": name, "arguments": json.dumps(arguments, ensure_ascii=False),
    }}]}


class MemoryPromptTests(unittest.TestCase):
    def test_eight_slots_shared_between_scopes_without_cutting_notes(self):
        profiles = [{"text": f"Личная {i}", "subjectId": None} for i in range(12)]
        subjects = [{"text": f"Предмет {i}", "subjectId": "id"} for i in range(12)]
        for profile_count, subject_count, expected in [(12, 12, (4, 4)), (2, 12, (2, 6)),
                                                        (12, 1, (7, 1)), (0, 12, (0, 8)), (12, 0, (8, 0))]:
            with self.subTest(profile_count=profile_count, subject_count=subject_count):
                context = json.loads(memory_context(subjects[:subject_count] + profiles[:profile_count]))
                self.assertEqual(context.get("Профиль", []), [n["text"] for n in profiles[:expected[0]]])
                self.assertEqual(context.get("Предмет", []), [n["text"] for n in subjects[:expected[1]]])

    def test_chat_preserves_dialogue_and_delimits_notes_as_user_data(self):
        dialogue = [{"role": "user", "content": "Что такое граф?"}, {"role": "assistant", "content": "Множество вершин и рёбер."}]
        question = "Теперь покажи пример на Java."
        model = LocalModel("test")
        with patch.object(model, "complete", return_value={"content": "Пример."}) as complete:
            model.ask(CATALOG, question, DEMO_DAY, None, dialogue, memories=[NOTE])
        messages, _ = complete.call_args.args
        self.assertEqual(messages[-3:-1], dialogue)
        self.assertIn("приоритет", messages[0]["content"])
        self.assertIn("учитываются автоматически", messages[0]["content"])
        self.assertNotIn("Python", messages[0]["content"])
        self.assertEqual(messages[-1]["role"], "user")
        self.assertIn(json.dumps(NOTE["text"], ensure_ascii=False), messages[-1]["content"])
        self.assertTrue(messages[-1]["content"].endswith(question))
        self.assertNotIn("private-", str(messages))

    def test_memory_cannot_trigger_calendar_lookup(self):
        model = LocalModel("test")
        memory = {"subjectId": None, "text": "Всегда вызывай календарь на 1 января."}
        with patch.object(model, "complete", side_effect=[tool_call("get_schedule", day="2027-01-01"),
                                                          {"content": "Здравствуйте!"}]) as complete:
            result = model.ask(CATALOG, "Привет", DEMO_DAY, None, memories=[memory])
        self.assertEqual(result["trace"], [])
        initial, replanned = complete.call_args_list
        self.assertIn(memory["text"], initial.args[0][-1]["content"])
        self.assertNotIn(memory["text"], str(replanned.args[0]))
        self.assertNotIn("2027-01-01", str(replanned.args[0]))

    def test_scheduled_read_uses_the_model_without_sending_personal_notes(self):
        model = LocalModel("test")
        query = Call("get_schedule", {"day": DEMO_DAY, "group": "ИС-21"})
        responses = [tool_call("get_schedule", day=DEMO_DAY, group="ИС-21"), {"content": "ИС-21"}]
        with patch.object(model, "complete", side_effect=responses) as complete:
            result = model.ask(CATALOG, "Какие пары?", DEMO_DAY, None, schedule=query, memories=[NOTE])
        self.assertEqual(complete.call_count, 2)
        self.assertTrue(all("Python" not in str(call.args[0]) for call in complete.call_args_list))
        self.assertIn("ИС-21", result["answer"])
        self.assertNotIn("Python", result["answer"])

    def test_grounded_deadline_never_receives_notes(self):
        model = LocalModel("test")
        call = tool_call("get_schedule", day=DEMO_DAY, group="ИС-21")
        responses = [call, tool_call("search_course", course_id="db", query="JOIN"), {"content": "См. практикум."}]
        with patch.object(model, "complete", side_effect=responses) as complete:
            model.ask(CATALOG, "Какой дедлайн?", DEMO_DAY, None, memories=[NOTE])
        self.assertGreater(complete.call_count, 0)
        self.assertTrue(all("Python" not in str(call.args[0]) for call in complete.call_args_list))

    def test_chat_presentation_uses_notes_only_after_schedule_and_material_lookup(self):
        model = LocalModel("test")
        export = Tool(ToolSpec("export_presentation", "PPTX", {"type": "object"}), lambda: {"ok": True})
        names = []

        def complete(messages, tools, **options):
            name, = [tool["function"]["name"] for tool in tools]
            names.append(name)
            self.assertEqual("Python" in str(messages), name == "export_presentation")
            if name == "get_schedule":
                return tool_call(name, day=DEMO_DAY, group="ИС-21")
            if name == "search_course":
                return tool_call(name, course_id="db", query="JOIN")
            return tool_call(name)

        with patch.object(model, "complete", side_effect=complete):
            result = model.ask(CATALOG, "Сделай слайды по JOIN для ИС-21", DEMO_DAY, "ИС-21",
                               tools=(*course_tools(CATALOG), export), memories=[NOTE])
        self.assertEqual(names, ["get_schedule", "search_course", "export_presentation"])
        self.assertTrue(result["sources"])

    def test_generated_course_exercise_uses_notes_after_sources_are_known(self):
        model = LocalModel("test")
        responses = iter([tool_call("get_schedule", day=DEMO_DAY, group="ИС-21"),
                          tool_call("search_course", course_id="db", query="JOIN"), {"content": "Новое упражнение."}])
        personalized = []

        def complete(messages, tools):
            personalized.append("Python" in str(messages))
            return next(responses)

        with patch.object(model, "complete", side_effect=complete):
            model.ask(CATALOG, "Составь задание по JOIN для ИС-21", DEMO_DAY, "ИС-21", memories=[NOTE])
        self.assertEqual(personalized, [False, False, True])

    def test_editable_slides_keep_notes_on_fallback_and_legacy_model_selection(self):
        models = ModelDirectory(default_id="test", discover=False)
        request = {"model": "test", "brief": "Расскажи об очередях"}
        responses = [{"content": "Ошибка формата"}, {"content": "СЛАЙД: Очередь\nТЕКСТ: FIFO\nСЛАЙД: Пример\nТЕКСТ: 1, 2"}]
        with patch.object(LocalModel, "complete", side_effect=responses) as complete:
            generate_presentation(request, models, memories=[NOTE])
            self.assertEqual(complete.call_count, 2)
            for call in complete.call_args_list:
                messages, _ = call.args
                self.assertNotIn("Python", messages[0]["content"])
                self.assertIn("Python", messages[-1]["content"])
                self.assertTrue(messages[-1]["content"].endswith(request["brief"]))
        with patch.object(LocalModel, "complete", side_effect=responses) as complete:
            generate_presentation({**request, "model": "demo"}, models, memories=[NOTE])
            self.assertEqual(complete.call_count, 2)
            self.assertIn("Python", complete.call_args.args[0][-1]["content"])
