import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { h } from "vue";
import { renderToString } from "vue/server-renderer";
import { createServer } from "vite";
import { calendarLayout } from "../src/calendar-layout.js";
import { subjectHue } from "../src/calendar-colors.js";

const day = "2026-12-02";
const lesson = (start, end) => ({ start: day + "T" + start + "+09:00", end: day + "T" + end + "+09:00" });

test("цвет предмета сохраняется при смене группы, регистра и пробелов", () => {
  const hue = subjectHue({ course: "Базы данных", course_id: "db", group: "ИС-21" });
  assert.equal(subjectHue({ course: "  БАЗЫ  ДАННЫХ ", group: "ПИ-22" }), hue);
  const names = ["Математика", "Физика", "Анализ данных", "Базы данных"];
  assert.equal(new Set(names.map(course => subjectHue({ course }))).size, names.length);
});

test("сетке нужны колонки только для занятий, которые пересекаются по времени", () => {
  const { firstHour, lastHour, columns: [{ events }] } = calendarLayout([day], [
    lesson("11:00", "12:30"), lesson("08:30", "09:30"), lesson("09:00", "10:00"), lesson("09:30", "10:30"),
  ]);
  assert.deepEqual([firstHour, lastHour], [8, 21]);
  assert.deepEqual(events.map(e => [e.from, e.lane, e.lanes]), [[510, 0, 2], [540, 1, 2], [570, 0, 2], [660, 0, 1]]);
});

test("ночное занятие занимает обе даты в Якутске, окончание в полночь не создаёт следующую карточку", () => {
  const overnight = { start: "2026-12-02T14:30:00Z", end: "2026-12-02T15:30:00Z" };
  const midnight = { start: "2026-12-02T22:00:00+09:00", end: "2026-12-03T00:00:00+09:00" };
  const { firstHour, lastHour, columns } = calendarLayout([day, "2026-12-03"], [overnight, midnight]);
  assert.deepEqual([firstHour, lastHour], [0, 24]);
  assert.deepEqual(columns.map(c => c.events.map(e => [e.from, e.to])), [[[1320, 1440], [1410, 1440]], [[0, 30]]]);
  const empty = calendarLayout(["2026-12-04"], [overnight]);
  assert.deepEqual([empty.firstHour, empty.lastHour, empty.columns[0].events], [9, 21, []]);
});

test("недельный календарь показывает диапазон дат, занятия и текущее время по Якутску", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: Calendar } = await vite.ssrLoadModule("/src/components/ScheduleCalendar.vue");
  const lessons = JSON.parse(readFileSync(new URL("../../demo/schedule.json", import.meta.url)));
  const props = { day, today: day, now: "2026-12-01T23:00:00Z", lessons, saveLesson: async () => {}, courses: [
    { id: "db", name: "Базы данных", group: "ИС-21" }, { id: "analytics", name: "Анализ данных", group: "ПИ-22" },
  ] };
  const view = updates => renderToString(h(Calendar, { ...props, ...updates }));
  const weekly = await view();
  assert.equal([...weekly.matchAll(/class="lesson"/g)].length, 3);
  assert.deepEqual([...weekly.matchAll(/<time\b[^>]*\bdata-day="([^"]+)"/g)].map(match => match[1]),
    ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05", "2026-12-06"]);
  const heading = weekly.match(/<h2\b[^>]*\bid="schedule-calendar-heading"[^>]*>(.*?)<\/h2>/s)?.[1];
  assert.match(heading, /30\s+ноя.*6\s+дек.*2026/isu);
  assert.doesNotMatch(weekly, />\s*(?:Календарь|Время|День|Неделя)\s*</u);
  assert.match(weekly, /09:00–10:30 · Базы данных · практика · ИС-21 · SQL JOIN · ауд\. А-305/);
  assert.match(weekly, /Время Якутска/);
  assert.equal([...weekly.matchAll(/\bdata-calendar-now\b/g)].length, 1);
  assert.match(weekly, /Сейчас 08:00 по Якутску/u);
  const position = Number(weekly.match(/--now-position:\s*([-\d.]+)%/)?.[1]);
  assert.ok(position >= 0 && position <= 100, "В 08:00 линия уже находится в пределах шкалы");
  function checkTodayColumn(html, date, column) {
    const lines = [...html.matchAll(/<[^>\s]+\b[^>]*\bdata-calendar-today-line\b[^>]*>/g)];
    assert.equal(lines.length, 1);
    assert.equal(lines[0][0].match(/\bdata-day="([^"]+)"/)?.[1], date);
    assert.equal(Number(lines[0][0].match(/grid-column:\s*(\d+)/)?.[1]), column);
  }
  checkTodayColumn(weekly, day, 3);
  checkTodayColumn(await view({ day: "2026-12-06", today: "2026-12-06", now: "2026-12-06T14:59:00Z" }), "2026-12-06", 7);
  checkTodayColumn(await view({ day: "2026-12-07", today: "2026-12-07", now: "2026-12-06T15:00:00Z" }), "2026-12-07", 1);
  assert.match(weekly, /data-create-lesson/);
  assert.match(weekly, /<label[^>]*>Курс\s*<select/);
  assert.match(weekly, /<label[^>]*>Период\s*<select/);
  assert.match(weekly, /<button\b[^>]*aria-controls="schedule-filters"[^>]*aria-expanded="false"/);
  const groupStyles = [...weekly.matchAll(/class="group-option calendar-group-color"[^>]*style="--group-hue:([\d.]+)/g)];
  assert.equal(new Set(groupStyles.map(match => match[1])).size, 2);
  const subjectStyle = /class="lesson-text calendar-subject-color"[^>]*style="--subject-hue:([\d.]+)/g;
  const recolored = await view({ lessons: [lessons[0], lessons[1], { ...lessons[2], group: "ПИ-22" }] });
  const subjectHues = [...recolored.matchAll(subjectStyle)].map(match => match[1]);
  assert.equal(subjectHues.length, 3);
  assert.equal(subjectHues[0], subjectHues[2]);
  assert.notEqual(subjectHues[0], subjectHues[1]);
  const filtered = await view({ hiddenGroups: ["ИС-21"] });
  assert.equal([...filtered.matchAll(/class="lesson"/g)].length, 1);
  const checkbox = name => [...filtered.matchAll(/<input\b[^>]*>/g)].map(match => match[0])
    .find(input => input.includes('value="' + name + '"'));
  assert.doesNotMatch(checkbox("ИС-21"), /\bchecked\b/);
  assert.match(checkbox("ПИ-22"), /\bchecked\b/);
  const hidden = await view({ hiddenGroups: ["ИС-21", "ПИ-22"] });
  assert.match(hidden, /Выберите группу/);
  assert.doesNotMatch(hidden, /class="lesson"/);
  const emptyGroup = await view({ courses: [...props.courses, { group: "ИС-30" }], hiddenGroups: ["ИС-21", "ПИ-22"] });
  assert.match(emptyGroup, /Нет занятий для выбранных групп/);
  assert.match(emptyGroup, /Показать все/);
  assert.match(emptyGroup, /class="group-count"[^>]*>1\/3</);
  const nextWeek = await view({ day: "2026-12-10" });
  assert.match(nextWeek, /Занятий нет\./);
  assert.doesNotMatch(nextWeek, /data-calendar-(?:now|today-line)/);
  const oneDay = await view({ range: { start: day, end: day }, courseId: "analytics" });
  assert.equal([...oneDay.matchAll(/class="lesson"/g)].length, 1);
  assert.equal([...oneDay.matchAll(/class="day-heading/g)].length, 1);
  assert.match(oneDay, /Б-204/);
  const list = await view({ range: { start: "2026-11-29", end: "2026-12-09" }, courseId: "db" });
  assert.match(list, /calendar-agenda/);
  assert.equal([...list.matchAll(/class="agenda-lesson"/g)].length, 2);
  const loading = await view({ loading: true });
  const unavailable = await view({ error: "Нет связи" });
  assert.doesNotMatch(loading, /class="lesson"|Занятий нет\./);
  assert.match(unavailable, /Нет связи.*Повторить/s);
  for (const html of [loading, unavailable]) {
    assert.match(html, /<button\b[^>]*data-create-lesson[^>]*disabled/);
    assert.doesNotMatch(html, /class="day-track[^"]*editable/);
  }
  const { default: Mini } = await vite.ssrLoadModule("/src/components/CalendarShortcut.vue");
  const preview = updates => renderToString(h(Mini, { today: day, now: props.now, lessons, ...updates }));
  assert.doesNotMatch(await preview({ error: "Нет связи" }), /data-mini-calendar/);
  assert.match(await preview({ error: "Нет связи" }), /Повторить загрузку/);
  assert.doesNotMatch(await preview({ loading: true }), /data-mini-calendar|Повторить загрузку/);
});
