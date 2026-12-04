import assert from "node:assert/strict";
import test from "node:test";
import { encodeFile, fileError, importCourseMappings, lessonTime, mapImportedCourses, validChanges } from "../src/calendar-proposal.js";
import { courseOptions } from "../src/course-options.js";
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

test("импорт требует явно выбрать одноимённый курс и использует выбор для всех занятий", () => {
  const options = courseOptions([
    { id: "physics-1", name: "Физика", group: "ИС-21" },
    { id: "physics-2", name: "Физика", group: "ИС-22" },
    { id: "subject:database", name: "Базы данных", group: "" },
  ]);
  const input = ["Физика", "физика", " БАЗЫ   ДАННЫХ ", "Физкультура"].map(course => ({
    action: "create", lesson: { course, start: lesson.start, end: lesson.end },
  }));
  const pending = importCourseMappings(input, options, new Map());
  assert.deepEqual(pending.map(({ name, value }) => [name, value]), [
    ["Физика", ""], ["БАЗЫ   ДАННЫХ", "subject:database"], ["Физкультура", null],
  ]);
  assert.equal(mapImportedCourses(input, pending), null);
  const resolved = importCourseMappings(input, options, new Map([[pending[0].key, "physics-2"]]));
  const mapped = mapImportedCourses(input, resolved);
  assert.deepEqual(mapped.map(change => change.lesson.courseId), ["physics-2", "physics-2", "subject:database", undefined]);
  assert.deepEqual(mapped.map(change => change.lesson.course), ["Физика", "Физика", "Базы данных", "Физкультура"]);
  assert.equal(input[0].lesson.courseId, undefined);
});

test("если список курсов изменился, импорт проверяет выбор ещё раз", () => {
  const input = [{ action: "create", lesson: { ...lesson, course: "Физика" } }, changes[0]];
  const [{ key }] = importCourseMappings(input, [], new Map());
  const oldChoice = new Map([[key, "physics-old"]]);
  const options = courseOptions([{ id: "subject:new", name: "Физика" }]);
  const mapping = importCourseMappings(input, options, oldChoice);
  assert.equal(mapping[0].value, "");
  assert.equal(mapImportedCourses(input, mapping), null);
  const resolved = importCourseMappings(input, options, new Map([[key, "subject:new"]]));
  const [created, updated] = mapImportedCourses(input, resolved);
  assert.equal(created.lesson.courseId, "subject:new");
  assert.deepEqual(updated, changes[0]);
});

test("импорт разбирает одноимённые курсы по группам и сохраняет для каждой группы свой выбор", () => {
  const options = courseOptions([
    { id: "physics-1", name: "Физика", group: "ИС-21" },
    { id: "physics-2", name: "Физика", group: "ИС-22" },
    { id: "physics-3", name: "Физика", group: "ИС-23" },
    { id: "subject:physics-4", name: "Физика", group: "ИС-23" },
  ]);
  const input = ["ИС-21", "ИС-22", "ис-21", "ИС-23", "ИС-25"].map(group => ({
    action: "create", lesson: { course: "Физика", start: lesson.start, end: lesson.end, group },
  }));
  const pending = importCourseMappings(input, options, new Map());
  assert.deepEqual(pending.map(({ group, value }) => [group, value]), [
    ["ИС-21", "physics-1"], ["ИС-22", "physics-2"], ["ИС-23", ""], ["ИС-25", ""],
  ]);
  assert.equal(mapImportedCourses(input, pending), null);
  const choices = new Map([[pending[2].key, "subject:physics-4"], [pending[3].key, "physics-2"]]);
  const resolved = importCourseMappings(input, options, choices);
  assert.deepEqual(mapImportedCourses(input, resolved).map(change => change.lesson.courseId),
    ["physics-1", "physics-2", "physics-1", "subject:physics-4", "physics-2"]);
});

test("импорт просит подтвердить курс, если его название совпадает, а известная группа отличается", () => {
  const options = courseOptions([{ id: "physics-1", name: "Физика", group: "ИС-21" }]);
  const input = [{ action: "create", lesson: { ...lesson, course: "Физика", group: "ИС-22" } }];
  const [mapping] = importCourseMappings(input, options, new Map());
  assert.equal(mapping.value, "");
});
