"""Explicit memory commands in the current user message."""

import re


_SAVE = re.compile(
    r"запомни(?:\s+(для всех чатов|для этого предмета))?(?:\s*:\s*|(?:,\s*|\s+)что\s+)(.*)",
    re.IGNORECASE | re.DOTALL,
)
_LIST = re.compile(r"(?:что ты (?:обо мне )?помнишь|покажи (?:мою )?память)[?!.]?", re.IGNORECASE)


def memory_reply(question, subject_id, *, save, read):
    if not isinstance(question, str) or len(question) > 2000:
        return None
    question = question.strip()
    match = _SAVE.fullmatch(question)
    if match:
        scope, text = match.groups()
        scope = (scope or "").casefold()
        if scope == "для всех чатов":
            subject_id = None
        if scope == "для этого предмета" and subject_id is None:
            answer = "Откройте чат нужного предмета и повторите команду."
        elif not text.strip():
            answer = "После «Запомни:» напишите, что сохранить."
        else:
            save(text.strip(), subject_id)
            answer = "Сохранил в памяти этого предмета." if subject_id else "Сохранил в памяти для всех чатов."
    elif _LIST.fullmatch(question):
        notes = read(subject_id)
        sections = []
        for specific, title in ((False, "Для всех чатов"), (True, "Для этого предмета")):
            lines = ["- " + note["text"] for note in notes if (note["subjectId"] is not None) == specific]
            if lines:
                sections.append(title + "\n" + "\n".join(lines))
        answer = "\n\n".join(sections) or "Для этого чата пока нет сохранённых заметок."
    elif question.casefold() == "запомни":
        answer = "Напишите «Запомни:» и добавьте текст заметки."
    else:
        return None
    return {"answer": answer, "sources": [], "trace": [], "choices": [], "memoryHandled": True}
