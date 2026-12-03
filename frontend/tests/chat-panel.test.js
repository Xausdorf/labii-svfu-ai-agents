import assert from "node:assert/strict";
import test from "node:test";
import { createRenderer, h, reactive, ssrContextKey } from "vue";
import { renderToString } from "vue/server-renderer";
import { createServer } from "vite";
import { restoreMessages } from "../src/chat-messages.js";

const small = "GigaChat/GigaChat-4-37B-A3";
const large = "GigaChat/GigaChat-4-708B-A41";
const models = { defaultId: small, models: [{ id: small, label: "GigaChat 4 · 37B" }, { id: large, label: "GigaChat 4 · 708B" }] };

test("восстановленный ответ показывает формулы, таблицу, код и источник в одном сообщении", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: ChatPanel } = await vite.ssrLoadModule("/src/components/ChatPanel.vue");
  const text = [
    "## Среднее значение", "Для $n$ наблюдений:", "", "$$\\bar{x}=\\frac{1}{n}\\sum_{i=1}^{n}x_i$$",
    "", "| Выборка | Среднее |", "| --- | ---: |", "| 2, 4 | $3$ |",
    "", "```python", "label = '$n$'", "```",
  ].join("\n");
  const messages = restoreMessages([{ role: "assistant", text,
    sources: [{ document: "Практикум", section: "Среднее", text: "Два наблюдения.", source_id: "sample" }] }]);
  const html = await renderToString(h(ChatPanel, {
    chat: { id: "sample", modelId: "demo", messages, draft: "" }, request() {}, persist() {},
  }));
  assert.match(html, /<h2>Среднее значение<\/h2>/);
  assert.equal((html.match(/<math\b/g) || []).length, 3);
  assert.match(html, /<mfrac>/);
  assert.match(html, /<th scope="col"[^>]*>Среднее<\/th>/);
  assert.match(html, /<pre data-language="python"><code>label = &#39;\$n\$&#39;<\/code>/);
  assert.ok(html.includes("Практикум") && html.includes("Скопировать ответ"));
  assert.ok(html.includes('href="/api/materials?source=sample"'));
});

test("гостю доступен вход, жюри — примеры, преподавателю — обычный чат", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: ChatPanel } = await vite.ssrLoadModule("/src/components/ChatPanel.vue");
  const chat = { id: "sample", messages: [], draft: "", modelId: "demo" };
  const page = (profile, directory = models) => renderToString(h(ChatPanel, { chat, profile, directory, request() {}, persist() {} }));
  const guest = await page({ guest: true });
  assert.match(guest, /Войдите, чтобы начать чат/);
  assert.doesNotMatch(guest, /id="chat-form"|Примеры вопросов/);
  const jury = await page({ demo: true });
  assert.match(jury, /Примеры вопросов/);
  assert.match(jury, /Расписание пар/);
  const teacher = await page({ guest: false, demo: false });
  assert.match(teacher, /id="chat-form"/);
  assert.doesNotMatch(teacher, /Примеры вопросов/);
  assert.ok(teacher.includes(large) && teacher.includes(small));
  for (const html of [guest, jury]) assert.doesNotMatch(html, /Модель ответа|GigaChat 4/);
  const pc = { id: "local:workstation", label: "GigaChat 4 · 37B · на ПК" };
  const local = await page({}, { defaultId: pc.id, models: [pc] });
  assert.ok(local.includes(pc.label));
  assert.doesNotMatch(local, /<select|конкурсный API/);
  const mixed = await page({}, { defaultId: pc.id, models: [pc, ...models.models] });
  assert.match(mixed, /<select[^>]*value="local:workstation"/);
  chat.modelId = pc.id;
  const removed = await page({});
  assert.match(removed, /<select[^>]*value="local:workstation"/);
  assert.match(removed, /Локальная модель недоступна/);
});

test("восстановление оставляет источники, уточнения и параметры прерванной отправки", () => {
  const source = { document: "Практикум", section: "Практика 4", text: "Сдайте SQL", source_id: "db/p4" };
  const answer = { role: "assistant", text: "Для какой группы?", sources: [source],
    choices: ["ИС-21"], question: "Что сдавать?", day: "2026-12-02" };
  const request = { question: answer.question, day: answer.day, group: "ИС-21", model: "model-a", history: [], subjectId: null };
  const result = restoreMessages([answer, { role: "user", text: "ИС-21", pending: request }]);
  assert.deepEqual(result[0], answer);
  assert.deepEqual(result[1], { role: "user", text: "ИС-21" });
  assert.equal(result[2].role, "service");
  assert.deepEqual(result[2].request, request);
  assert.deepEqual(restoreMessages(result), result);
  assert.deepEqual(restoreMessages(null), []);
});

test("восстановленный ответ может открыть предпросмотр той же версии задания", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: ChatPanel } = await vite.ssrLoadModule("/src/components/ChatPanel.vue");
  const homeworkId = "d1f884f4-8938-4768-a431-fad4ee464a11";
  const messages = restoreMessages([{ role: "assistant", text: "Проверьте задание", homeworkId,
    homeworkPreviewVersion: 2, homeworkPreview: { token: "secret" } }]);
  assert.equal(messages[0].homeworkPreviewVersion, 2);
  assert.equal(messages[0].homeworkPreview, undefined);
  const html = await renderToString(h(ChatPanel, {
    chat: { id: "sample", modelId: "demo", messages, draft: "" }, profile: { guest: false }, request() {}, persist() {},
  }));
  assert.match(html, /aria-haspopup="dialog"[^>]*>Предпросмотр публикации<\/button>/);
});

test("композер сохраняет длинную вставку и считает символы так же, как сервер", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: Composer } = await vite.ssrLoadModule("/src/components/Composer.vue");
  const draft = "📐".repeat(2000);
  const exact = await renderToString(h(Composer, { draft }));
  assert.doesNotMatch(exact, /maxlength|aria-invalid="true"|aria-label="Отправить сообщение" disabled/);
  assert.match(exact, /2000 из 2000 символов/);
  const exceeded = await renderToString(h(Composer, { draft: draft + "я" }));
  assert.ok(exceeded.includes(draft + "я") && exceeded.includes('aria-invalid="true"'));
  assert.match(exceeded, /aria-label="Отправить сообщение" disabled/);
  assert.match(exceeded, /2001 из 2000 символов/);
});

async function chatFixture(t) {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: ChatPanel } = await vite.ssrLoadModule("/src/components/ChatPanel.vue");
  // Mount the SFC with a comment as its view to exercise real Vue unmounts in Node.
  const renderer = createRenderer({
    createComment: () => ({}), insert() {}, remove() {}, parentNode: () => null, nextSibling: () => null,
  });
  const writes = [];
  const requests = [];
  function mount(chat, owner, courses = []) {
    const app = renderer.createApp({ ...ChatPanel, render: () => null }, {
      chat, profile: { id: owner }, directory: models, day: "2026-12-02", courses,
      request: (_url, options) => new Promise((resolve, reject) => requests.push({ ...options, resolve, reject })),
      persist: target => writes.push([target.id, target.busy, target.messages.at(-1).role]),
    });
    app.provide(ssrContextKey, { modules: new Set() });
    const actions = app.mount({}).$.setupState;
    return { ask: actions.ask, retry: actions.retry, stop: actions.stop, unmount: () => app.unmount() };
  }
  return { mount, requests, writes };
}

test("после смены чата и предмета повтор сохраняет выбранную модель, профиль и область памяти", async t => {
  const { mount, requests, writes } = await chatFixture(t);
  const a = reactive({ id: "one", subjectId: "math", modelId: large, draft: "Первый вопрос", messages: [], busy: false });
  const b = reactive({ id: "two", modelId: "demo", draft: "Другой вопрос", messages: [], busy: false });
  const first = mount(a, "teacher-a");
  const pending = first.ask(a.draft);
  assert.equal(a.busy, true);
  first.unmount();
  a.modelId = small;
  const second = mount(b, "teacher-b");
  const other = second.ask(b.draft);
  requests[1].resolve({ answer: "Ответ для второго чата" });
  await other;
  requests[0].reject(new Error("Нет связи"));
  await pending;
  assert.deepEqual(writes, [["one", true, "user"], ["two", true, "user"], ["two", false, "assistant"], ["one", false, "service"]]);
  assert.equal(b.messages.at(-1).text, "Ответ для второго чата");
  assert.equal(JSON.parse(requests[0].body).model, large);
  assert.equal(JSON.parse(requests[0].body).subjectId, "math");
  assert.ok(Number.isSafeInteger(JSON.parse(requests[0].body).sentAt));
  assert.equal(requests[0].headers["X-Account-Id"], "teacher-a");
  assert.equal(JSON.parse(requests[1].body).subjectId, null);
  assert.equal(requests[1].headers["X-Account-Id"], "teacher-b");
  assert.deepEqual(JSON.parse(requests[0].body).history, []);
  assert.equal(JSON.parse(requests[1].body).model, small);
  assert.deepEqual(JSON.parse(requests[1].body).history, []);

  second.unmount();
  // A retry after reload and a move still belongs to the original subject.
  a.messages = restoreMessages(JSON.parse(JSON.stringify(a.messages)));
  a.subjectId = "algebra";
  const reopened = mount(a, "teacher-a");
  const retry = reopened.retry();
  assert.deepEqual(JSON.parse(requests[2].body), JSON.parse(requests[0].body));
  assert.equal(requests[2].headers["X-Account-Id"], "teacher-a");
  reopened.unmount();
  b.draft = "Неотправленный текст";
  const returned = mount(b, "teacher-b");
  requests[2].resolve({ answer: "Ответ для первого чата" });
  await retry;
  assert.deepEqual(a.messages.map(m => m.text), ["Первый вопрос", "Ответ для первого чата"]);
  assert.equal(a.draft, "");
  assert.equal(b.draft, "Неотправленный текст");
  assert.equal(b.messages.length, 2);
  returned.unmount();
});

test("повтор старого запроса сохраняет его область при следующем переносе чата", async t => {
  const { mount, requests } = await chatFixture(t);
  const question = "Объясни JOIN на примере.";
  const chat = reactive({ id: "one", subjectId: "db", modelId: "local", draft: "", messages: [
    { role: "user", text: question }, { role: "service", text: "Нет связи", request: { question, model: "local", modelId: "demo" } },
  ] });
  const panel = mount(chat, "teacher");
  t.after(panel.unmount);
  const legacy = panel.retry();
  assert.equal(JSON.parse(requests[0].body).model, small);
  assert.ok(!("modelId" in JSON.parse(requests[0].body)));
  assert.equal(JSON.parse(requests[0].body).subjectId, "db");
  assert.ok(Number.isSafeInteger(JSON.parse(requests[0].body).sentAt));
  requests[0].reject(new Error("Нет связи"));
  await legacy;
  chat.messages = restoreMessages(JSON.parse(JSON.stringify(chat.messages)));
  chat.subjectId = "other";
  const next = panel.retry();
  assert.deepEqual(JSON.parse(requests[1].body), JSON.parse(requests[0].body));
  requests[1].resolve({ answer: "Ответ." });
  await next;
});

test("обычный чат отправляет файл один раз и сохраняет контекст уточнения после перезагрузки", async t => {
  const { mount, requests } = await chatFixture(t);
  const file = new File(["private source rows"], "Расписание.txt");
  const chat = reactive({ id: "one", modelId: "local", messages: [], draft: "", draftFile: file });
  const first = mount(chat, "teacher-a");
  const pending = first.ask("");
  await new Promise(resolve => setImmediate(resolve));
  const body = JSON.parse(requests[0].body);
  assert.equal(body.question, "");
  assert.equal(body.chatId, "one");
  assert.equal(body.attachment.filename, file.name);
  assert.equal(Buffer.from(body.attachment.content, "base64").toString(), "private source rows");
  assert.ok(!JSON.stringify(chat.messages).includes(body.attachment.content));
  assert.equal(chat.messages[0].attachmentName, file.name);
  requests[0].resolve({ answer: "Какое имя указано в документе?", attachmentId: "doc-token" });
  await pending;
  assert.equal(chat.retryFile, null);
  first.unmount();
  chat.messages = restoreMessages(JSON.parse(JSON.stringify(chat.messages)));
  const reopened = mount(chat, "teacher-a");
  t.after(reopened.unmount);
  const answer = reopened.ask("Иванов Иван");
  const followup = JSON.parse(requests[1].body);
  assert.equal(followup.attachmentId, "doc-token");
  assert.equal(followup.attachment, undefined);
  requests[1].reject(Object.assign(new Error("Прикрепите файл повторно."), { code: "attachment_expired" }));
  await answer;
  const otherQuestion = reopened.ask("Что сдавать?");
  assert.equal(JSON.parse(requests[2].body).attachmentId, undefined);
  requests[2].resolve({ answer: "Задание." });
  await otherQuestion;
});

test("остановка после возврата в чат восстанавливает вопрос и отбрасывает запоздалый ответ", async t => {
  const { mount, requests } = await chatFixture(t);
  const chat = reactive({ id: "one", draft: "Задание", modelId: "local", messages: [], busy: false });
  const first = mount(chat, "teacher");
  const pending = first.ask(chat.draft);
  first.unmount();
  const reopened = mount(chat, "teacher");
  t.after(reopened.unmount);
  reopened.stop();
  assert.ok(requests[0].signal.aborted);
  assert.equal(chat.busy, false);
  assert.equal(chat.draft, "Задание");
  chat.messages = restoreMessages(JSON.parse(JSON.stringify(chat.messages)));
  assert.equal(chat.messages.at(-1).stopped, true);
  const retry = reopened.ask(chat.draft);
  assert.equal(chat.draft, "");
  requests[0].resolve({ answer: "Запоздалый ответ" });
  await pending;
  assert.ok(chat.busy);
  chat.draft = "Следующий вопрос";
  reopened.stop();
  requests[1].reject(new Error("AbortError"));
  await retry;
  assert.equal(chat.draft, "Следующий вопрос");
  assert.deepEqual(chat.messages.map(m => m.text), ["Задание", "Ответ остановлен."]);
});
