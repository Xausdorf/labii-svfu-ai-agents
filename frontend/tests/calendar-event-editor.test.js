import assert from "node:assert/strict";
import test from "node:test";
import { h } from "vue";
import { renderToString } from "vue/server-renderer";
import { createServer } from "vite";

test("форма занятия использует якутские дату и время по обе стороны полуночи", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: Editor } = await vite.ssrLoadModule("/src/components/CalendarEventEditor.vue");
  const day = "2026-12-02";
  const render = props => renderToString(h(Editor, { day, save() {}, ...props }));
  const dates = html => [...html.matchAll(/<input\b[^>]*type="datetime-local"[^>]*>/g)]
    .map(match => match[0].match(/\bvalue="([^"]+)"/)[1]);
  assert.deepEqual(dates(await render({ startMinute: 1410 })), ["2026-12-02T23:30", "2026-12-03T01:00"]);
  const withSubjects = await render({
    courses: [{ id: "agents", name: "ИИ агенты" }, { id: "subject:pe", name: "Физкультура" }],
    subjects: [{ id: "pe", name: "Физкультура" }, { id: "algebra", name: "Алгебра" }],
  });
  assert.match(withSubjects, /<option value="subject:algebra"[^>]*>Алгебра/);
  assert.match(withSubjects, /<option value="agents"[^>]*>ИИ агенты/);
  assert.equal((withSubjects.match(/<option value="subject:pe"/g) || []).length, 1);
  const lesson = {
    id: "catalog:17", course: "Алгебра", start: "2026-12-02T14:30:00Z", end: "2026-12-02T15:30:00Z",
  };
  const editing = await render({ lesson, remove() {} });
  assert.deepEqual(dates(editing), ["2026-12-02T23:30", "2026-12-03T00:30"]);
  assert.match(editing, /Изменения увидите только вы/);
  assert.match(editing, />Удалить</);
  const shortLesson = { ...lesson, start: "2026-12-02T14:30:10Z", end: "2026-12-02T14:30:50Z" };
  assert.doesNotMatch(await render({ lesson: shortLesson }), /aria-invalid="true"/);
});

test("редактор сохраняет текущий курс среди совпадающих названий", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: Editor } = await vite.ssrLoadModule("/src/components/CalendarEventEditor.vue");
  const lesson = {
    id: "catalog:17", course_id: "math-a", course: "Алгебра", start: "2026-12-02T00:00:00Z", end: "2026-12-02T01:00:00Z",
  };
  const courses = [
    { id: "math-a", name: "Алгебра", group: "ИС-21" },
    { id: "math-b", name: "Алгебра", group: "ИС-22" },
    { id: "subject:math", name: "Алгебра", group: "ИС-21" },
  ];
  const html = await renderToString(h(Editor, { day: "2026-12-02", lesson, courses, save() {} }));
  assert.match(html, /<option value="math-a"[^>]*selected[^>]*>Алгебра · ИС-21 · Общее расписание/);
  assert.match(html, /<option value="subject:math"[^>]*>Алгебра · ИС-21 · Мой курс/);
  assert.match(html, /<option value="math-b"[^>]*>Алгебра · ИС-22/);
});
