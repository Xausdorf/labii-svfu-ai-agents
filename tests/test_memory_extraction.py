import json
import unittest
from unittest.mock import Mock

from teaching_assistant.local_model import LocalModelError
from teaching_assistant.memory_extraction import extract_memories


class MemoryExtractionTests(unittest.TestCase):
    def test_ordinary_declarations_update_a_stable_slot(self):
        model = Mock()
        for value in ("короткие", "подробные"):
            sentence = f"Я предпочитаю {value} ответы"
            facts = extract_memories(f"{sentence}. Объясни рекурсию.", in_subject=False, model=model)
            self.assertEqual(facts, [{"scope": "profile", "key": "answer.detail", "text": sentence}])
        model.complete.assert_not_called()

    def test_subject_preferences_and_boundaries(self):
        question = "Мне нравятся примеры на Python. На всех моих курсах я предпочитаю короткие ответы."
        facts = extract_memories(question, in_subject=True)
        self.assertEqual([(fact["key"], fact["scope"]) for fact in facts],
                         [("examples.language", "subject"), ("answer.detail", "profile")])
        self.assertEqual(extract_memories("В этой группе я предпочитаю короткие ответы.", in_subject=False), [])

    def test_separate_a_habit_from_the_requested_task_in_one_sentence(self):
        question = "Я предпочитаю короткие ответы, поэтому объясни цикл кратко."
        self.assertEqual(extract_memories(question, in_subject=False)[0]["text"], "Я предпочитаю короткие ответы")
        model = Mock()
        sentence = "Мне удобнее, когда объяснение строится на аналогиях"
        model.complete.return_value = {"content": json.dumps({"slot": "examples.style", "evidence": sentence})}
        self.assertEqual(extract_memories(sentence + ", покажи это на циклах.", in_subject=True, model=model)[0]["text"], sentence)

    def test_course_progress_can_be_updated_independently_per_topic_and_group(self):
        def progress(text):
            return extract_memories(text, in_subject=True)[0]

        before = progress("Мы пока не проходили рекурсию.")
        after = progress("Мы уже прошли рекурсию.")
        self.assertEqual((before["scope"], before["key"]), ("subject", after["key"]))
        self.assertEqual(before["text"], "Мы пока не проходили рекурсию")
        self.assertNotEqual(after["key"], progress("Мы уже прошли циклы.")["key"])
        self.assertNotEqual(progress("Группа ИС-21 уже прошла циклы.")["key"],
                            progress("Группа ИС-22 уже прошла циклы.")["key"])
        self.assertEqual(extract_memories("Мы уже прошли рекурсию.", in_subject=False), [])

    def test_skip_once_only_quotes_third_party_sensitive_and_requests(self):
        model = Mock()
        for text in (
            "Сегодня я предпочитаю короткие ответы.", "Я предпочитаю короткие ответы в этот раз.",
            "Мой коллега предпочитает подробные ответы.", "Мы уже прошли рекурсию?",
            "Переведи: Я предпочитаю короткие ответы.", "Коллега написал:\nЯ предпочитаю короткие ответы.",
            "Вот сообщение студента:\nЯ предпочитаю короткие ответы.", "Студент написал:\nМы уже прошли рекурсию.",
            "«Мы уже прошли рекурсию».", "Запомни: я предпочитаю короткие ответы.", "Объясни на примере Python.",
            "Мы уже прошли диагностику студента Иванова.", "Я предпочитаю примеры из переписки с Иван Петров.",
            "Я обычно объясняю примеры с паролем password123.", "Мой телефон 89123456789. Я предпочитаю короткие ответы.",
            "Я предпочитаю не короткие ответы.", "Если бы мы уже прошли рекурсию, было бы проще.",
            "Мой пароль нужен для входа.", "Покажи расписание на завтра.", "Сделай презентацию.",
        ):
            with self.subTest(text=text):
                self.assertEqual(extract_memories(text, in_subject=True, model=model), [])
        model.complete.assert_not_called()

    def test_at_most_three_facts_and_last_value_wins_within_the_turn(self):
        facts = extract_memories("Мы прошли циклы. Мы прошли функции. Я люблю короткие ответы. "
                                 "Мы прошли графы. Я предпочитаю подробные ответы.", in_subject=True)
        self.assertEqual(len(facts), 3)
        self.assertEqual(facts[-1]["text"], "Я предпочитаю подробные ответы")

    def test_semantic_pass_sees_only_one_candidate_and_selects_a_category(self):
        sentence = "Я привык объяснять материал через сравнения"
        model = Mock()
        model.complete.return_value = {"content": json.dumps({"slot": "examples.style", "evidence": sentence})}
        result = extract_memories(sentence + ". Покажи определение графа.", in_subject=False, model=model)
        self.assertEqual(result, [{"scope": "profile", "key": "examples.style", "text": sentence}])
        model.complete.assert_called_once()
        messages, tools = model.complete.call_args.args
        self.assertEqual(tools, [])
        self.assertEqual(json.loads(messages[1]["content"])["statement"], sentence)
        self.assertNotIn("определение графа", str(messages))
        self.assertEqual(model.complete.call_args.kwargs["timeout"], 5)

    def test_semantic_progress_needs_the_literal_topic_and_an_active_subject(self):
        sentence = "Мы уверенно решаем задачи на деревья"
        model = Mock()
        def classify(topic):
            model.complete.return_value = {"content": json.dumps({"slot": "course.coverage", "evidence": sentence, "topic": topic})}
            return extract_memories(sentence, in_subject=True, model=model)

        self.assertEqual(extract_memories(sentence, in_subject=False, model=model), [])
        model.complete.assert_not_called()
        self.assertEqual(classify("циклы"), [])
        facts = classify("деревья")
        self.assertEqual(facts[0]["key"], extract_memories("Мы прошли деревья.", in_subject=True)[0]["key"])

    def test_unverified_and_failed_classifications_are_ignored_without_retry(self):
        sentence = "Я обычно объясняю на наглядных примерах"
        for reply in (
            {}, {"content": "сломанный JSON"}, {"tool_calls": [{}]},
            {"content": json.dumps({"slot": "examples.style", "evidence": "Нужны иллюстрации"})},
            {"content": json.dumps({"slot": "examples.style", "evidence": sentence, "private": "x"})},
            {"content": json.dumps({"slot": "personal.phone", "evidence": sentence})},
            {"content": json.dumps({"slot": "course.coverage", "evidence": sentence})},
        ):
            with self.subTest(reply=reply):
                model = Mock()
                model.complete.return_value = reply
                self.assertEqual(extract_memories(sentence, in_subject=True, model=model), [])
                model.complete.assert_called_once()
        model = Mock()
        model.complete.side_effect = LocalModelError("Сервер выключен")
        self.assertEqual(extract_memories(sentence, in_subject=True, model=model), [])
        model.complete.assert_called_once()
