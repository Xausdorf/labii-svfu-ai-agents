import assert from "node:assert/strict";
import test from "node:test";
import { encodeFile, fileError, lessonTime, validChanges } from "../src/calendar-proposal.js";
import { restoreMessages } from "../src/chat-messages.js";

const lesson = { id: "catalog:7", revision: 1, course: "Анализ данных", start: "2026-11-28T14:30:00Z", end: "2026-11-28T16:00:00Z" };
const changes = [{ action: "update", lesson, before: { ...lesson, revision: 0 } }];

test("перенос через полночь показывает обе даты в расписании Якутска", () => {
  const label = lessonTime(lesson);
  assert.match(label, /28 ноября.+23:30/);
  assert.match(label, /29 ноября.+01:00/);
});

test("после перезагрузки сохраняются подтверждаемая правка и признак уточнения", () => {
  const [question, preview] = restoreMessages([
    { role: "assistant", text: "Уточните группу.", calendarClarification: true },
    { role: "assistant", text: "Перенести занятие?", calendarChanges: changes },
  ]);
  assert.equal(question.calendarClarification, true);
  assert.deepEqual(preview.calendarChanges, changes);
  assert.equal(validChanges([{ action: "update", lesson, before: { course: "Некорректные даты" } }]), false);
  assert.equal(validChanges([{ action: "delete", lesson: { ...lesson, revision: undefined } }]), false);
});

test("браузер принимает только поддерживаемый файл до 1 МБ и сохраняет исходные байты CSV", async () => {
  const expected = Buffer.from("Предмет;Группа\nАлгебра;ИС-21", "utf8");
  const file = new File([expected], "Расписание.CSV");
  assert.equal(fileError(file), "");
  assert.deepEqual(Buffer.from(await encodeFile(file), "base64"), expected);
  assert.equal(fileError({ name: "таблица.xls", size: 1 }), "");
  assert.ok(fileError({ name: "программа.exe", size: 1 }));
  assert.ok(fileError({ name: "таблица.xlsx", size: 1024 * 1024 + 1 }));
});
