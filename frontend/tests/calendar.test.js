import assert from "node:assert/strict";
import test from "node:test";
import { effectScope, nextTick, ref } from "vue";
import { clock, currentMinute, daysFrom, weekStart } from "../src/calendar.js";
import { useCalendar } from "../src/use-calendar.js";

const today = "2026-12-02";
const lab = { course_id: "db", group: "ИС-21", start: today + "T09:00:00+09:00", end: today + "T10:30:00+09:00" };
const evening = { course_id: "analytics", group: "ПИ-22", start: "2026-12-03T23:00:00+09:00", end: "2026-12-04T00:00:00+09:00" };
const settle = async () => { await new Promise(resolve => setImmediate(resolve)); await nextTick(); };

test("учебная неделя и отметка времени считаются по учебной дате в Якутске", () => {
  assert.equal(weekStart("2027-01-03"), "2026-12-28");
  assert.deepEqual(daysFrom("2028-02-28", 3), ["2028-02-28", "2028-02-29", "2028-03-01"]);
  assert.equal(currentMinute(today, "2026-12-01T15:00:00Z"), 0);
  assert.equal(currentMinute(today, "2026-12-02T14:59:59Z"), 1439);
  assert.equal(currentMinute(today, "2026-12-02T15:00:00Z"), null);
  assert.equal(currentMinute(today, "2026-12-02T10:30:00"), null);
  assert.equal(currentMinute(today, undefined), null);
  assert.equal(clock(8 * 60), "08:00");
  assert.equal(clock(24 * 60), "24:00");
});

test("галочки управляют миниатюрой и сохраняются при повторном открытии календаря", async t => {
  const scope = effectScope();
  t.after(() => scope.stop());
  const calls = [];
  const calendar = scope.run(() => useCalendar(async url => {
    calls.push(url);
    return { lessons: [lab, evening] };
  }, ref(today)));
  await settle();
  calendar.open();
  assert.deepEqual(calendar.previewLessons.value, [lab, evening]);
  assert.equal(calendar.day.value, today);
  assert.deepEqual(calls, ["/api/calendar?start=2026-11-30&days=7"]);
  calendar.hiddenGroups.value = ["ИС-21"];
  assert.deepEqual(calendar.previewLessons.value, [evening]);
  calendar.hiddenGroups.value = ["ИС-21", "ПИ-22"];
  assert.deepEqual(calendar.previewLessons.value, []);
  calendar.opened.value = false;
  calendar.open();
  assert.deepEqual(calendar.hiddenGroups.value, ["ИС-21", "ПИ-22"]);
  calendar.hiddenGroups.value = [];
  calendar.day.value = "2026-12-03";
  assert.deepEqual(calendar.result.value.lessons, [lab, evening]);
  assert.equal(calls.length, 1);
});

test("открытый сегодняшний день следует за полуночью, а просмотр другой недели сохраняется", async t => {
  const day = ref("2027-01-03"), scope = effectScope(), requests = [];
  t.after(() => scope.stop());
  const calendar = scope.run(() => useCalendar(async url => {
    requests.push(url);
    return { lessons: [] };
  }, day));
  calendar.open();
  calendar.hiddenGroups.value = ["ИС-21"];
  assert.equal(calendar.day.value, "2027-01-03");
  day.value = "2027-01-04";
  await settle();
  assert.equal(calendar.day.value, "2027-01-04");
  assert.ok(requests.includes("/api/calendar?start=2027-01-04&days=7"));
  calendar.day.value = "2027-01-20";
  await settle();
  day.value = "2027-01-05";
  await settle();
  assert.equal(calendar.day.value, "2027-01-20");
  assert.deepEqual(calendar.hiddenGroups.value, ["ИС-21"]);
});

test("запоздалый ответ другой недели не подменяет выбранную неделю, после сбоя можно повторить", async t => {
  const pending = [];
  const scope = effectScope();
  t.after(() => scope.stop());
  const calendar = scope.run(() => useCalendar(() => new Promise((resolve, reject) => pending.push({ resolve, reject })), ref(today)));
  pending[0].resolve({ lessons: [lab] });
  await settle();
  calendar.open();
  calendar.day.value = "2026-12-09";
  await nextTick();
  calendar.day.value = "2026-12-16";
  await nextTick();
  pending[2].reject(new Error("Расписание недоступно."));
  pending[1].resolve({ lessons: [evening] });
  await settle();
  assert.equal(calendar.result.value.error, "Расписание недоступно.");
  assert.deepEqual(calendar.result.value.lessons, []);
  calendar.retry();
  await nextTick();
  pending[3].resolve({ lessons: [] });
  await settle();
  assert.deepEqual(calendar.result.value, { lessons: [], loading: false, error: "" });
  calendar.day.value = today;
  assert.deepEqual(calendar.result.value.lessons, [lab]);
});

test("правка обновляет миниатюру и открытую неделю, одна и та же неделя загружается один раз", async t => {
  const scope = effectScope(), calls = [];
  t.after(() => scope.stop());
  const calendar = scope.run(() => useCalendar(async url => {
    calls.push(url);
    return { lessons: [] };
  }, ref(today)));
  await settle();
  calendar.open();
  calendar.refresh();
  await settle();
  assert.equal(calls.length, 2);
  calendar.day.value = "2026-12-09";
  await settle();
  calendar.refresh();
  await settle();
  assert.deepEqual(calls.slice(3).sort(), [
    "/api/calendar?start=2026-11-30&days=7", "/api/calendar?start=2026-12-07&days=7",
  ]);
});

test("миниатюра повторяет загрузку текущей недели во время просмотра другой недели", async t => {
  const scope = effectScope(), calls = [];
  t.after(() => scope.stop());
  const calendar = scope.run(() => useCalendar(async url => {
    calls.push(url);
    if (calls.length === 2) throw new Error("Нет связи");
    return { lessons: [url.includes("2026-11-30") ? lab : evening] };
  }, ref(today)));
  await settle();
  calendar.open();
  calendar.retryPreview();
  await settle();
  calendar.day.value = "2026-12-09";
  await settle();
  assert.equal(calendar.previewState.value.error, "Нет связи");
  assert.deepEqual(calendar.result.value.lessons, [evening]);
  calendar.retryPreview();
  await settle();
  assert.equal(calls.at(-1), "/api/calendar?start=2026-11-30&days=7");
  assert.deepEqual(calendar.previewState.value, { lessons: [lab], error: "", loading: false });
  assert.deepEqual(calendar.result.value.lessons, [evening]);
});

test("курс и включительные даты уходят в запрос календаря, миниатюра сохраняет текущую неделю", async t => {
  const scope = effectScope(), calls = [];
  t.after(() => scope.stop());
  const calendar = scope.run(() => useCalendar(async url => {
    calls.push(url);
    return { lessons: url.includes("course_id") ? [evening] : [lab, evening] };
  }, ref(today)));
  calendar.open();
  calendar.courseId.value = "personal:Физика 1";
  calendar.range.value = { start: "2026-11-26", end: "2026-12-03" };
  await settle();
  assert.deepEqual(Object.fromEntries(new URL(calls.at(-1), "http://localhost").searchParams),
    { start: "2026-11-26", end: "2026-12-03", course_id: "personal:Физика 1" });
  assert.deepEqual(calendar.result.value.lessons, [evening]);
  assert.deepEqual(calendar.previewLessons.value, [lab, evening]);
  calendar.courseId.value = "";
  calendar.range.value = null;
  await settle();
  assert.deepEqual(calendar.result.value.lessons, [lab, evening]);
});
