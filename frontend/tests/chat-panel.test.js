import assert from "node:assert/strict";
import test from "node:test";
import { createRenderer, h, reactive, ssrContextKey } from "vue";
import { renderToString } from "vue/server-renderer";
import { createServer } from "vite";
import { restoreMessages } from "../src/chat-messages.js";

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
    chat: { id: "sample", modelId: "demo", messages, draft: "" }, request() {}, persist() {}, models: [],
  }));
  assert.match(html, /<h3>Среднее значение<\/h3>/);
  assert.equal((html.match(/<math\b/g) || []).length, 3);
  assert.match(html, /<mfrac>/);
  assert.match(html, /<th scope="col"[^>]*>Среднее<\/th>/);
  assert.match(html, /<pre data-language="python"><code>label = &#39;\$n\$&#39;<\/code>/);
  assert.ok(html.includes("Практикум") && html.includes("Скопировать ответ"));
});

test("восстановление оставляет источники, уточнения и параметры прерванной отправки", () => {
  const source = { document: "Практикум", section: "Практика 4", text: "Сдайте SQL", source_id: "db/p4" };
  const answer = { role: "assistant", text: "Для какой группы?", sources: [source],
    choices: ["ИС-21"], question: "Что сдавать?", day: "2026-12-02" };
  const request = { question: answer.question, day: answer.day, group: "ИС-21", model: "model-a", history: [] };
  const result = restoreMessages([answer, { role: "user", text: "ИС-21", pending: request }]);
  assert.deepEqual(result[0], answer);
  assert.deepEqual(result[1], { role: "user", text: "ИС-21" });
  assert.equal(result[2].role, "service");
  assert.deepEqual(result[2].request, request);
  assert.deepEqual(restoreMessages(result), result);
  assert.deepEqual(restoreMessages(null), []);
});

test("после смены активного чата ответ и повтор принадлежат первоначальному чату и модели", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: ChatPanel } = await vite.ssrLoadModule("/src/components/ChatPanel.vue");
  // Mount the SFC with a comment as its view to exercise real Vue unmounts in Node.
  const renderer = createRenderer({
    createComment: () => ({}), insert() {}, remove() {}, parentNode: () => null, nextSibling: () => null,
  });
  const writes = [];
  const requests = [];
  function mount(chat) {
    const app = renderer.createApp({ ...ChatPanel, render: () => null }, {
      chat, day: "2026-12-02",
      request: (_url, options) => new Promise((resolve, reject) => requests.push({ body: options.body, resolve, reject })),
      persist: target => writes.push([target.id, target.busy, target.messages.at(-1).role]),
    });
    app.provide(ssrContextKey, { modules: new Set() });
    const actions = app.mount({}).$.setupState;
    return { ask: actions.ask, retry: actions.retry, unmount: () => app.unmount() };
  }

  const a = reactive({ id: "one", modelId: "model-a", draft: "Первый вопрос", messages: [], busy: false });
  const b = reactive({ id: "two", modelId: "demo", draft: "Другой вопрос", messages: [], busy: false });
  const first = mount(a);
  const pending = first.ask(a.draft);
  assert.equal(a.busy, true);
  first.unmount();
  a.modelId = "model-b";
  const second = mount(b);
  const other = second.ask(b.draft);
  requests[1].resolve({ answer: "Ответ для второго чата" });
  await other;
  requests[0].reject(new Error("Нет связи"));
  await pending;
  assert.deepEqual(writes, [["one", true, "user"], ["two", true, "user"], ["two", false, "assistant"], ["one", false, "service"]]);
  assert.equal(b.messages.at(-1).text, "Ответ для второго чата");
  assert.equal(JSON.parse(requests[0].body).model, "model-a");
  assert.deepEqual(JSON.parse(requests[0].body).history, []);
  assert.equal(JSON.parse(requests[1].body).model, "demo");
  assert.equal(JSON.parse(requests[1].body).history, undefined);

  second.unmount();
  const reopened = mount(a);
  const retry = reopened.retry();
  assert.equal(requests[2].body, requests[0].body);
  reopened.unmount();
  b.draft = "Неотправленный текст";
  const returned = mount(b);
  requests[2].resolve({ answer: "Ответ для первого чата" });
  await retry;
  assert.deepEqual(a.messages.map(m => m.text), ["Первый вопрос", "Ответ для первого чата"]);
  assert.equal(a.draft, "");
  assert.equal(b.draft, "Неотправленный текст");
  assert.equal(b.messages.length, 2);
  returned.unmount();
});
