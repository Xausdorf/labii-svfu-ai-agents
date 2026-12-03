"""Verify the assignment deadline, cancellation and corrected preview across time zones."""
from urllib.parse import urlsplit

from playwright.sync_api import expect

from evals.web_protocol import published_count


def run(s):
    task = s.ask("Подготовь практическое задание по JOIN для ИС-21.")
    assignment_id = task["homeworkId"]
    for question, due_at, display in (
        ("Срок 6 декабря в 21:15 по московскому времени. Опубликуй.", "2026-12-07T03:15:00+09:00", "03:15"),
        ("Опубликуй это задание со сроком 7 декабря в 10:30 по Якутску.", "2026-12-07T10:30:00+09:00", "10:30"),
    ):
        reply = s.ask(question)
        assert reply.get("homeworkPreview"), reply["answer"]
        draft = reply["homeworkPreview"]["assignment"]
        assert (draft["id"], draft["group"], draft["dueAt"]) == (assignment_id, "ИС-21", due_at), draft
        assert published_count(s.dsn) == 0
        dialog = s.page.get_by_role("dialog")
        expect(dialog).to_contain_text(display)
        if display == "03:15":
            dialog.get_by_role("button", name="Вернуться к чату").click()
            expect(dialog).not_to_be_visible()
    with s.page.expect_response(lambda r: urlsplit(r.url).path == "/api/homework/confirm") as confirmation:
        dialog.get_by_role("button", name="Опубликовать для ИС-21").click()
    assert confirmation.value.status == 200 and published_count(s.dsn) == 1
    final = s.post_homework("detail", {"id": assignment_id})["assignment"]
    assert final["publicationId"] and final["dueAt"] == due_at
    return ("21:15 по московскому времени отобразилось как 03:15 следующего дня в Якутске. "
            "После отмены и замены срока опубликована одна работа для ИС-21 со сроком 10:30.")
