import base64
import io
import json
import unittest
from datetime import date, time
from unittest.mock import Mock

from openpyxl import Workbook
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from teaching_assistant.schedule_import import import_schedule


def file(name, contents):
    return {"filename": name, "content": base64.b64encode(contents).decode("ascii")}


def csv_file(*rows):
    return file("Расписание.csv", ("Дата;Время;Дисциплина;Группа;Преподаватель;Ауд.\n" +
                                  "\n".join(rows)).encode("cp1251"))


def pdf_file(*lines):
    writer = PdfWriter()
    page = writer.add_blank_page(700, 800)
    font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                             NameObject("/BaseFont"): NameObject("/Courier")})
    page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject(
        {NameObject("/F1"): writer._add_object(font)})})
    content = DecodedStreamObject()
    content.set_data(("BT /F1 9 Tf 10 780 Td 14 TL " + " ".join(f"({line}) Tj T*" for line in lines) +
                      " ET").encode("ascii"))
    page[NameObject("/Contents")] = writer._add_object(content)
    buffer = io.BytesIO()
    writer.write(buffer)
    return file("Schedule.pdf", buffer.getvalue())


class ScheduleImportTests(unittest.TestCase):
    def setUp(self):
        self.csv = csv_file(
            "02.12.2026;9:00-10:30;Физика;Ф-11;Иванов И. П.;210",
            "02.12.2026;11:00-12:30;Химия;Ф-11;Петров П. И.;13",
            "03.12.2026;11:00-12:30;Оптика;Ф-11;доцент Иванов Иван Петрович;11",
            "32.12.2026;11:00-12:30;Оптика;Ф-11;Иванов И. П.;11")

    def test_csv_dates_initials_filtering_and_partial_errors_without_model(self):
        model = Mock()
        result = import_schedule(self.csv, display_name="Иван Иванов", model=model)
        changes = result["calendarChanges"]
        self.assertFalse(result["needsTeacher"])
        self.assertEqual([c["lesson"]["course"] for c in changes], ["Физика", "Оптика"])
        self.assertEqual(changes[0]["lesson"]["start"], "2026-12-02T09:00:00+09:00")
        self.assertIn("строка 5", result["warnings"][0])
        model.complete.assert_not_called()

    def test_empty_profile_and_teacher_selection(self):
        self.assertTrue(import_schedule(self.csv, display_name="Гость")["needsTeacher"])
        missing = import_schedule(self.csv, display_name="Белова Елизавета")
        self.assertTrue(missing["needsTeacher"])
        result = import_schedule(dict(self.csv, teacher="Петров П. И."), display_name="Гость")
        self.assertEqual([c["lesson"]["room"] for c in result["calendarChanges"]], ["13"])

    def test_namesakes_must_be_disambiguated_and_colliding_initials_left_out(self):
        schedule = csv_file("02.12.2026;09:00-10:30;Физика;1;Иванов Иван Петрович;210",
                            "03.12.2026;09:00-10:30;Оптика;2;Иванов Илья Павлович;211",
                            "04.12.2026;09:00-10:30;Химия;3;Иванов И. П.;212")
        initial = import_schedule(schedule, display_name="Иванов И. П.")
        self.assertTrue(initial["needsTeacher"])
        self.assertFalse(initial["calendarChanges"])
        full = import_schedule(schedule, display_name="Иванов Илья Павлович")
        self.assertEqual([c["lesson"]["course"] for c in full["calendarChanges"]], ["Оптика"])
        self.assertTrue(full["warnings"])

    def test_native_excel_date_time_multisheet_and_hidden_sheet(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["Утверждено деканатом"])
        titles = ["Дата занятия", "Начало", "Окончание", "Преподаватель", "Предмет", "Тип", "Тема"]
        row = [date(2026, 12, 2), time(9), time(10, 30), "Иванов И.П.", "Физика", "лекция", "Оптика"]
        sheet.append(titles)
        sheet.append(row)
        for name in ("Вторая неделя", "Архив"):
            tab = book.create_sheet(name)
            tab.append(titles)
            tab.append([date(2026, 12, 9), *row[1:]])
        tab.sheet_state = "hidden"
        buffer = io.BytesIO()
        book.save(buffer)
        result = import_schedule(file("Пары.XLSX", buffer.getvalue()), display_name="Иванов Иван Петрович")
        self.assertEqual([c["lesson"]["start"] for c in result["calendarChanges"]],
                         ["2026-12-02T09:00:00+09:00", "2026-12-09T09:00:00+09:00"])
        self.assertFalse(result["warnings"])

    def test_text_pdf_table_and_image_only_page(self):
        document = pdf_file("Date;Time;Course;Group;Teacher;Room",
                            "02.12.2026;09:00-10:30;Optics;A;John Smith;202")
        result = import_schedule(document, display_name="John Smith")
        self.assertEqual(result["calendarChanges"][0]["lesson"]["course"], "Optics")
        with self.assertRaisesRegex(ValueError, "скана"):
            import_schedule(pdf_file(), display_name="Иванов Иван")

    def test_weekly_term_expands_only_explicit_dates_and_vertical_merges(self):
        book = Workbook()
        sheet = book.active
        sheet.append(["День недели", "Начало периода", "Конец периода", "Преподаватель", "Дисциплина",
                      "Группа", "Время", "Четность недели", "Дата первой пары"])
        sheet.append(["ср", "01.12.2026", "18.12.2026", "Иванов И.П.", "Физика", "Ф-1", "09:00-10:30"])
        sheet.append([None, None, None, None, "Оптика", "Ф-2", "13:00-14:30", "числитель", "02.12.2026"])
        sheet.append([None, None, None, None, "Алгебра", "Ф-3", "15:00-16:30", "нечётная"])
        for col in "ABCD":
            sheet.merge_cells(f"{col}2:{col}4")
        buffer = io.BytesIO()
        book.save(buffer)
        result = import_schedule(file("Ноябрь.xlsx", buffer.getvalue()), display_name="Иванов Иван Петрович")
        lessons = [c["lesson"] for c in result["calendarChanges"]]
        self.assertEqual([r["start"][:10] for r in lessons if r["course"] == "Физика"],
                         ["2026-12-02", "2026-12-09", "2026-12-16"])
        self.assertEqual([r["start"][:10] for r in lessons if r["course"] == "Оптика"],
                         ["2026-12-02", "2026-12-16"])
        self.assertNotIn("Алгебра", [r["course"] for r in lessons])
        self.assertIn("дату первой пары", result["warnings"][0])

    def test_expansions_are_bounded_without_truncating_the_preview(self):
        rows = ("День недели;Начало периода;Конец периода;Преподаватель;Предмет;Время\n"
                "понедельник;01.01.2000;31.12.2099;Иванов Иван;Оптика;09:00-10:00")
        with self.assertRaisesRegex(ValueError, "100 занятий"):
            import_schedule(file("term.csv", rows.encode()), display_name="Иванов Иван")

    def test_unstructured_pdf_model_only_receives_matching_lines_and_must_quote_source(self):
        document = pdf_file("02.12.2026 09:00-10:30 Optics group A John Smith",
                            "02.12.2026 12:00-13:30 Algebra group B Mary Thomas")
        model = Mock()
        def answer(course):
            model.complete.return_value = {"tool_calls": [{"function": {"name": "extract_timetable_rows",
                "arguments": json.dumps({"rows": [{"row": 0, "teacher": "John Smith", "course": course}]})}}]}
            return import_schedule(document, display_name="John Smith", model=model)
        self.assertEqual(answer("Optics")["calendarChanges"][0]["lesson"]["end"], "2026-12-02T10:30:00+09:00")
        request = model.complete.call_args.args[0][-1]["content"]
        self.assertNotIn("Mary Thomas", request)
        invented = answer("Physics")
        self.assertFalse(invented["calendarChanges"])
        self.assertTrue(invented["warnings"])
        offline = import_schedule(document, display_name="John Smith")
        self.assertFalse(offline["calendarChanges"])
        self.assertIn("таблица с заголовками", offline["warnings"][0])

    def test_rejects_invalid_file_or_oversized_encoded_payload(self):
        invalid = [file("test.xlsm", b"x"), file("test.xlsx", b"invalid"), file("test.pdf", b"not pdf"),
                   {"filename": "x.csv", "content": "!@@"}, {"filename": "x.csv", "content": "x" * 1_410_000}]
        for attachment in invalid:
            with self.subTest(filename=attachment["filename"]), self.assertRaises(ValueError):
                import_schedule(attachment, display_name="Smith John")
