import unittest
from unittest.mock import Mock, patch

from teaching_assistant.courses import Catalog
from teaching_assistant.demo import DATA_DIR
from teaching_assistant.web import Handler


class CalendarTests(unittest.TestCase):
    def setUp(self):
        self.catalog = Catalog(DATA_DIR, {"db"})
        self.handler = Handler.__new__(Handler)
        self.handler.catalog = Mock(return_value=self.catalog)
        self.handler.json_reply = Mock()

    def get(self, query):
        self.handler.path = "/api/calendar?" + query
        self.handler.do_GET()
        return self.handler.json_reply.call_args.args

    def test_week_reads_once_and_includes_only_allowed_lessons(self):
        with patch.object(self.catalog, "_load", wraps=self.catalog._load) as read:
            status, week = self.get("start=2026-11-28")
            read.assert_called_once_with("schedule.json")
        self.assertEqual(status, 200)
        self.assertEqual((week["start"], week["days"], week["timezone"]), ("2026-11-28", 7, "Asia/Yakutsk"))
        expected = self.catalog.get_schedule(day="2026-12-02") + self.catalog.get_schedule(day="2026-12-04")
        self.assertEqual(week["lessons"], expected)
        self.assertEqual([row["start"] for row in expected], ["2026-12-02T09:00:00+09:00", "2026-12-04T14:00:00+09:00"])
        self.assertTrue(all(row["end"].endswith("+09:00") for row in expected))

    def test_single_day_and_last_representable_day(self):
        status, day = self.get("start=2026-12-02&days=1")
        self.assertEqual((status, day["days"], day["lessons"]), (200, 1, self.catalog.get_schedule(day="2026-12-02")))
        for query in ["start=9999-12-31&days=1", "start=9999-12-25&days=7"]:
            with self.subTest(query=query):
                status, day = self.get(query)
                self.assertEqual((status, day["lessons"]), (200, []))

    def test_overnight_lessons_use_local_half_open_boundaries(self):
        intervals = [
            ("следующая неделя", "2026-12-06T15:00:00Z", "2026-12-06T16:00:00Z"),
            ("воскресенье", "2026-12-06T23:45:00+09:00", "2026-12-07T00:15:00+09:00"),
            ("начинается в понедельник", "2026-11-29T10:30:00-05:00", "2026-11-30T02:00:00+09:00"),
            ("переходит с воскресенья", "2026-11-29T14:30:00Z", "2026-11-30T02:00:00+10:00"),
            ("заканчивается до периода", "2026-11-29T14:00:00Z", "2026-11-29T15:00:00Z"),
            ("всю неделю", "2026-11-28T23:30:00+09:00", "2026-12-07T00:01:00+09:00"),
        ]
        rows = [{"course_id": "db", "topic": topic, "start": start, "end": end} for topic, start, end in intervals]
        with patch.object(self.catalog, "_load", return_value=rows):
            _, week = self.get("start=2026-11-30&days=7")
            _, day = self.get("start=2026-11-30&days=1")
            model_lessons = self.catalog.get_schedule(day="2026-11-30")
        self.assertEqual([row["topic"] for row in week["lessons"]], [
            "всю неделю", "переходит с воскресенья", "начинается в понедельник", "воскресенье",
        ])
        self.assertEqual(day["lessons"], week["lessons"][:3])
        overnight = day["lessons"][1]
        self.assertEqual((overnight["start"], overnight["end"]),
                         ("2026-11-29T23:30:00+09:00", "2026-11-30T01:00:00+09:00"))
        self.assertEqual(model_lessons, day["lessons"])

    def test_rejects_invalid_or_ambiguous_ranges(self):
        for query in ["", "start=", "start=2026-02-29", "start=20261202", "start=2026-W49-3",
                      "start=9999-12-26&days=7", "start=2026-12-02&start=2026-12-03",
                      "start=2026-12-02&days=0", "start=2026-12-02&days=367", "start=2026-12-02&days=",
                      "start=2026-12-02&end=2026-12-01", "start=2026-12-02&end=2026-12-05&days=3",
                      "start=2026-12-02&end=2026-12-04&end=2026-12-07", "start=2026-12-02&days=1&days=7"]:
            with self.subTest(query=query):
                status, error = self.get(query)
                self.assertEqual(status, 400)
                self.assertTrue(error["error"])

    def test_course_and_group_filters_obey_catalog_access(self):
        all_courses = Catalog(DATA_DIR, {"db", "analytics"})
        with patch.object(self.handler, "catalog", return_value=all_courses):
            for filters, expected in [
                ("course_id=db", ["db", "db"]),
                ("group=пи-22", ["analytics"]),
                ("course_id=analytics&group=ПИ-22", ["analytics"]),
                ("course_id=db&group=ПИ-22", []),
            ]:
                with self.subTest(filters=filters):
                    status, week = self.get("start=2026-11-30&" + filters)
                    self.assertEqual(status, 200)
                    self.assertEqual([row["course_id"] for row in week["lessons"]], expected)
        for filters in ["course_id=analytics", "course_id=unknown", "group=ПИ-22"]:
            with self.subTest(filters=filters):
                status, week = self.get("start=2026-11-30&" + filters)
                self.assertEqual((status, week["lessons"]), (200, []))
        for filters in ["group=", "course_id=db&course_id=analytics"]:
            with self.subTest(filters=filters):
                self.assertEqual(self.get("start=2026-11-30&" + filters)[0], 400)

    def test_inclusive_range_with_course_and_group(self):
        prefix = "start=2026-12-02&course_id=db&group=ИС-21&"
        status, result = self.get(prefix + "end=2026-12-04")
        self.assertEqual(status, 200)
        self.assertEqual((result["start"], result["end"], result["days"]), ("2026-12-02", "2026-12-04", 3))
        self.assertEqual([row["start"][:10] for row in result["lessons"]], ["2026-12-02", "2026-12-04"])
        self.assertEqual(self.get(prefix + "days=3"), (status, result))
        self.assertEqual(self.get("start=2026-12-03&end=2026-12-03&course_id=db")[1]["lessons"], [])

    def test_unavailable_schedule_is_reported(self):
        with patch.object(self.catalog, "_load", side_effect=OSError):
            status, error = self.get("start=2026-12-02&days=7")
        self.assertEqual(status, 503)
        self.assertTrue(error["error"])

    def test_source_times_require_an_explicit_offset_and_positive_duration(self):
        for end in ("2026-12-02T09:30:00", "2026-12-02T09:00:00+09:00"):
            rows = [{"course_id": "db", "start": "2026-12-02T09:00:00+09:00", "end": end}]
            with self.subTest(end=end), patch.object(self.catalog, "_load", return_value=rows):
                self.assertEqual(self.get("start=2026-12-02")[0], 503)
