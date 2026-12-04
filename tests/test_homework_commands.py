import unittest
from datetime import datetime

from teaching_assistant.account_errors import AccountError
from teaching_assistant.homework_commands import deadline_command


NOW = datetime.fromisoformat("2026-12-04T01:15:00+09:00")
DUE = "2026-12-06T18:00:00+09:00"


class HomeworkDeadlineCommands(unittest.TestCase):
    def test_explicit_deadline_edits_require_no_previous_prompt(self):
        for question in ("Срок 06.12.2026 в 18:00.", "Поставь дедлайн на 6 декабря в 18:00",
                         "Установите, пожалуйста, срок сдачи на 6 декабря в 18:00",
                         "Установи для домашнего задания для группы ИС-21 срок 6 декабря в 18:00",
                         "Добавь дедлайн к заданию на 6 декабря в 18:00",
                         "Пожалуйста, перенеси срок сдачи домашнего задания на 2026-12-06 18:00",
                         "Измени дату сдачи для группы ИС-21 на 6 декабря 2026 в 18:00",
                         "Продли срок до 6 декабря в 18:00, но пока не публикуй"):
            with self.subTest(question=question):
                command = deadline_command(question)
                self.assertIsNotNone(command)
                self.assertFalse(command.preview)
                self.assertEqual(command.parse(NOW), (DUE, None))

    def test_preview_in_either_clause_order_including_original_acceptance_step(self):
        for question in ("Срок 06.12.2026 в 18:00. Опубликуй",
                         "Добавь для дз срок 06.12.2026 18:00. Опубликуй дз",
                         "Срок 06.12.2026 в 18:00.\nОпубликуй",
                         "Поменяй дедлайн на 6 декабря в 18:00 и публикуй задание",
                         "Опубликуй этот дз со сроком сдачи до 06.12.2026 18:00",
                         "Опубликуй этот черновик для ПИ-22 с дедлайном 6 декабря в 18:00",
                         "Опубликуй задание для ИС-21, срок 06.12.2026 в 18:00",
                         "Опубликуй его до 6 декабря в 18:00",
                         "Опубликуй это задание с дедлайном 6 декабря в 18:00"):
            with self.subTest(question=question):
                command = deadline_command(question)
                self.assertIsNotNone(command)
                self.assertTrue(command.preview)
                self.assertEqual(command.parse(NOW), (DUE, None))

    def test_context_may_supply_a_date_or_a_clock(self):
        for value in ("06.12.2026 в 18:00", "в 18:00"):
            with self.subTest(value=value):
                self.assertIsNone(deadline_command(value))
                command = deadline_command(value, awaiting_deadline=True)
                self.assertFalse(command.preview)
                self.assertEqual(command.parse(NOW, pending_date="2026-12-06"), (DUE, None))
        date_only = deadline_command("6 декабря", awaiting_deadline=True)
        self.assertEqual(date_only.parse(NOW), (None, "2026-12-06"))
        with self.assertRaisesRegex(AccountError, "дату"):
            deadline_command("в 18:00", awaiting_deadline=True).parse(NOW)
        self.assertIsNone(deadline_command("18:00 будет удобно?", awaiting_deadline=True))

    def test_only_a_short_answer_can_continue_a_prior_preview_request(self):
        self.assertTrue(deadline_command("в 18:00", awaiting_deadline="preview").preview)
        self.assertTrue(deadline_command("06.12.2026 18:00", awaiting_deadline="preview").preview)
        self.assertFalse(deadline_command("в 18:00, не публикуй", awaiting_deadline="preview").preview)
        self.assertFalse(deadline_command("Установи срок завтра в 18:00", awaiting_deadline="preview").preview)
        self.assertFalse(deadline_command("в 18:00", awaiting_deadline="save").preview)

    def test_questions_negation_quotes_other_targets_and_publication_dates_are_not_edits(self):
        for question in ("Какой дедлайн?", "Срок сдачи завтра в 18:00?", "Не меняй срок до завтра",
                         "Срок сдачи неизвестен", "В методичке написано: срок 6 декабря в 18:00. Опубликуй",
                         "«Срок 6 декабря в 18:00. Опубликуй»", "Если срок завтра, опубликуй",
                         "Опубликуй завтра в 18:00", "В 18:00 опубликуй задание", "Опубликуй",
                         "Перенеси пару до 6 декабря в 18:00", "Опубликуй презентацию до 6 декабря",
                         "Опубликуй этот доклад со сроком сдачи до 6 декабря в 18:00",
                         "Отмени публикацию", "Я подтверждаю", "Опубликуй задание по физике до завтра",
                         "Опубликуй только после согласования, срок завтра в 18:00"):
            with self.subTest(question=question):
                self.assertIsNone(deadline_command(question, awaiting_deadline=True))

    def test_no_guessing_from_partial_malformed_or_ambiguous_values(self):
        for value in ("31 февраля в 18:00", "завтра в 25:05", "6 или 7 декабря в 18:00",
                      "завтра в 18:00 или 19:00", "6 декабря в 18:00 по Берлину",
                      "завтра в 18:00, если студент согласится", "6 декабря 18:00. Опубликуй завтра"):
            with self.subTest(value=value):
                command = deadline_command("Установи срок " + value)
                if command:
                    with self.assertRaises(AccountError):
                        command.parse(NOW)

    def test_relative_date_uses_the_named_timezone_at_midnight(self):
        command = deadline_command("Поставь дедлайн на завтра в 12:00 по Москве")
        self.assertEqual(command.parse(NOW), ("2026-12-04T18:00:00+09:00", None))
