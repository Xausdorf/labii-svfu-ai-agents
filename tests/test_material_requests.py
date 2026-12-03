import json
import unittest
from unittest.mock import Mock, patch

from read_model_fixture import ReadModel
from teaching_assistant.courses import Catalog, fragment_matches, search_terms
from teaching_assistant.demo import DATA_DIR, DEMO_DAY
from teaching_assistant.local_model import LocalModelError
from teaching_assistant.web import ask


class MaterialRequestTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog(DATA_DIR, {"db"})
        self.sources = []
        self.enterContext(patch.object(self.catalog, "search_course", return_value=self.sources))

    def add_source(self, identifier, content):
        self.sources.append({"document": "Методичка", "section": identifier, "source_id": identifier, "text": content})

    def test_search_accepts_inflected_topic_words_without_dropping_qualifiers(self):
        proof = {"document": "Методичка", "section": "Деревья и графы", "text": "Матрица смежности. CSV."}
        self.assertTrue(fragment_matches(proof, search_terms("по графам")))
        self.assertTrue(fragment_matches(proof, search_terms("матрицу смежности")))
        self.assertFalse(fragment_matches(proof, search_terms("графам и гиперболам")))
        self.assertFalse(fragment_matches(proof, search_terms("графам SQL")))
        self.assertFalse(fragment_matches(proof, search_terms("графика")))

    def ask(self, question, model=None, **options):
        return ask(self.catalog, {"question": question, "day": DEMO_DAY, "materialCourse": "db", **options}, model or ReadModel())

    def test_conflicting_due_dates_and_scores_show_both_citations_until_selection(self):
        self.add_source("first", "Графы. Сдайте работу в формате PDF. Срок сдачи: 8 декабря. Доказательство — 6 баллов.")
        self.add_source("second", "Графы. Сдайте работу в формате PDF. Срок сдачи: 9 декабря. Доказательство — 8 баллов.")
        self.add_source("example", "Графы. Разбор примера.")
        for question in ("Что сдавать по графам?", "Какие критерии оценки по графам?", "Какой срок по графам?"):
            result = self.ask(question)
            self.assertIn("критерии оценки", result["answer"])
            self.assertIn("срок сдачи", result["answer"])
            self.assertIn("Какой источник использовать?", result["answer"])
            self.assertCountEqual([row["source"] for row in result["materialOptions"]], ["first", "second"])
            for key in ("first", "second"):
                self.assertIn("/api/materials?source=" + key, result["answer"])
            selected = self.ask(question, materialSource="second")
            self.assertNotIn("6 баллов", selected["answer"])
            self.assertIn("8 баллов", selected["answer"])

    def test_missing_criteria_and_deadline_are_requested_from_teacher(self):
        self.add_source("first", "Графы. Сдайте файл с доказательством в формате PDF. Критерии не указаны.")
        for question, reply in (("Каковы критерии по графам?", "Какие критерии использовать?"),
                                ("Какой дедлайн по графам?", "К какой дате и времени")):
            model = ReadModel()
            original = model.complete
            def complete(messages, tools, **kwargs):
                if kwargs.get("json_mode"):
                    return {"content": json.dumps({"status": "missing", "answer": "Материал не содержит сведений.",
                                                   "source_ids": ["first"]})}
                return original(messages, tools, **kwargs)
            with patch.object(model, "complete", side_effect=complete):
                result = self.ask(question, model=model)
            self.assertIn(reply, result["answer"])
            self.assertIn("/api/materials?source=first", result["answer"])

    def test_selected_section_reaches_model_and_only_visible_citations_are_accepted(self):
        self.add_source("first", "Графы. Пропущен критерий.")
        self.add_source("second", "Графы. Докажите достижимость.")
        model = ReadModel()
        answer = {"status": "answer", "answer": "Сдайте доказательство достижимости.", "source_ids": ["second"]}
        search = {"tool_calls": [{"id": "search", "function": {"name": "search_course", "arguments": json.dumps({"course_id": "db", "query": "Графы"})}}]}
        model.complete = Mock(side_effect=[search, {"content": json.dumps(answer)}])
        payload = {"question": "Что сдавать по графам?", "day": DEMO_DAY, "materialCourse": "db", "materialSource": "second"}
        result = ask(self.catalog, payload, model=model)
        messages, tools = model.complete.call_args.args
        self.assertEqual(tools, [])
        self.assertTrue(model.complete.call_args.kwargs["json_mode"])
        self.assertEqual([s["source_id"] for s in json.loads(messages[-1]["content"])["sources"]], ["second"])
        self.assertIn(answer["answer"], result["answer"])
        self.assertIn("/api/materials?source=second", result["answer"])

        model.complete.side_effect = [search, {"content": json.dumps({**answer, "source_ids": ["first"]})}]
        with self.assertRaises(LocalModelError):
            ask(self.catalog, payload, model=model)

    def test_model_can_surface_conflicting_rules_without_numeric_markers(self):
        self.add_source("solo", "Докажите утверждение самостоятельно.")
        self.add_source("pair", "Работа выполняется только вдвоём.")
        model = ReadModel()
        search = {"tool_calls": [{"id": "search", "function": {"name": "search_course", "arguments": json.dumps({"course_id": "db", "query": "Графы"})}}]}
        model.complete = Mock(side_effect=[search, {"content": json.dumps({
            "status": "conflict", "answer": "В источниках различается допустимый состав команды.",
            "source_ids": ["solo", "pair"],
        })}])
        result = ask(self.catalog, {"question": "Какие правила по графам?", "day": DEMO_DAY, "materialCourse": "db"}, model)
        self.assertCountEqual([o["source"] for o in result["materialOptions"]], ["solo", "pair"])
        self.assertIn("Какой источник использовать?", result["answer"])

    def test_conflicting_submission_formats_reach_the_model_with_both_sources(self):
        self.add_source("alpha", "Сдайте работу в формате PDF.")
        self.add_source("beta", "Сдайте работу в формате CSV.")
        model = ReadModel()
        search = {"tool_calls": [{"id": "read", "function": {"name": "search_course",
                  "arguments": json.dumps({"course_id": "db", "query": "Графы"})}}]}
        explanation = "В первом разделе просят PDF, во втором — CSV."
        model.complete = Mock(side_effect=[search, {"content": json.dumps({
            "status": "conflict", "answer": explanation, "source_ids": ["alpha", "beta"],
        })}])
        result = self.ask("Что сдавать по графам?", model=model)
        self.assertIn(explanation, result["answer"])
        self.assertEqual({o["source"] for o in result["materialOptions"]}, {"alpha", "beta"})
        request = json.loads(model.complete.call_args.args[0][-1]["content"])
        self.assertEqual(request["verified_conflicts"], {"формат сдачи": ["alpha", "beta"]})
