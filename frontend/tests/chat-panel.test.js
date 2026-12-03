import assert from "node:assert/strict";
import test from "node:test";
import { createRenderer, h, reactive, ssrContextKey } from "vue";
import { renderToString } from "vue/server-renderer";
import { createServer } from "vite";
import { restoreMessages } from "../src/chat-messages.js";
import { routeModel, workstationModel } from "../src/chat-models.js";

const small = "GigaChat/GigaChat-4-37B-A3";
const large = "GigaChat/GigaChat-4-708B-A41";
const models = { defaultId: small, models: [{ id: small, label: "GigaChat 4 · 37B" }, { id: large, label: "GigaChat 4 · 708B" }] };
const mixed = { defaultId: workstationModel, models: [{ id: workstationModel, label: "GigaChat на ПК" }, ...models.models] };

test("при повторе старого запроса жюри используется назначенная сервером модель", () => {
  const jury = { defaultId: small, models: [models.models[0]], fixedModel: true };
  assert.equal(routeModel({ model: workstationModel }, jury).model, small);
});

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
  const pc = { id: "local:workstation", label: "GigaChat 4 · 37B · на ПК", aliases: ["old-local-id"] };
  const jury = await page({ demo: true }, { defaultId: small, models: [models.models[0]] });
  assert.match(jury, /Примеры вопросов/);
  assert.match(jury, /Расписание пар/);
  const teacher = await page({ guest: false, demo: false });
  assert.match(teacher, /id="chat-form"/);
  assert.doesNotMatch(teacher, /Примеры вопросов/);
  assert.ok(teacher.includes(large) && teacher.includes(small));
  assert.doesNotMatch(guest, /Модель ответа|GigaChat 4/);
  assert.ok(jury.includes(models.models[0].label));
  const local = await page({}, { defaultId: pc.id, models: [pc] });
  assert.ok(local.includes(pc.label));
  assert.doesNotMatch(local, /<select|конкурсный API/);
  const mixed = await page({}, { defaultId: pc.id, models: [pc, ...models.models] });
  assert.match(mixed, /<select[^>]*value="local:workstation"/);
  chat.modelId = "old-local-id";
  assert.match(await page({}, { defaultId: small, models: [...models.models, pc] }), /<select[^>]*value="local:workstation"/);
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
  const tab = new EventTarget();
  const previousWindow = globalThis.window;
  globalThis.window = tab;
  t.after(() => {
    if (previousWindow === undefined) delete globalThis.window;
    else globalThis.window = previousWindow;
  });
  function mount(chat, owner, courses = [], directory = models) {
    const app = renderer.createApp({ ...ChatPanel, render: () => null }, {
      chat, profile: { id: owner }, directory, day: "2026-12-02", courses,
      request: (_url, options) => new Promise((resolve, reject) => requests.push({ ...options, resolve, reject })),
      persist: target => writes.push([target.id, target.busy, target.messages.at(-1).role]),
    });
    app.provide(ssrContextKey, { modules: new Set() });
    const actions = app.mount({}).$.setupState;
    return { ask: actions.ask, retry: actions.retry, stop: actions.stop, unmount: () => app.unmount() };
  }
  return { mount, requests, writes, tab };
}

test("выбор курса по теме переживает обновление страницы и отправляет идентификатор курса", async t => {
  const { mount, requests } = await chatFixture(t);
  const question = "Что сдавать по JOIN?";
  const option = { id: "analytics", name: "Анализ данных", label: "Анализ данных · ПИ-22", groups: ["ПИ-22"] };
  const chat = reactive({ id: "test", draft: "", messages: restoreMessages([
    { role: "user", text: question },
    { role: "assistant", question, day: "2026-12-03", text: "По какому курсу нужны требования?", materialOptions: [option] },
  ]) });
  const mounted = mount(chat, "teacher", [{ id: option.id, name: option.name, group: "ПИ-22" }]);
  t.after(mounted.unmount);
  assert.deepEqual(chat.messages.at(-1).materialOptions, [option]);
  const done = mounted.ask(option.label, null, null, option);
  const body = JSON.parse(requests[0].body);
  assert.equal(body.question, question);
  assert.equal(body.materialCourse, option.id);
  assert.equal(body.group, undefined);
  requests[0].resolve({ answer: "Сдайте CSV" });
  await done;
});

test("выбор конкретной пары после перезагрузки сохраняет дату, исходный вопрос и ID", async t => {
  const { mount, requests } = await chatFixture(t);
  const question = "Какая ближайшая пара?";
  const options = [
    { courseId: "db", lessonId: "lesson-1", label: "Базы данных · А-305", aliases: ["А-305", "ИС-21"] },
    { courseId: "db", lessonId: "lesson-2", label: "Базы данных · Б-204", aliases: ["Б-204", "ИС-21"] },
  ];
  for (const [index, typed] of ["Б-204", "2", "ИС-21", "Новый вопрос", null].entries()) {
    const chat = reactive({ id: "test", draft: "", messages: restoreMessages([
      { role: "assistant", question, day: "2026-12-05", text: "Какое занятие?", choices: ["ИС-21"], scheduleOptions: options },
    ]) });
    const mounted = mount(chat, "teacher", [{ group: "ИС-21" }]);
    t.after(mounted.unmount);
    const done = typed ? mounted.ask(typed) : mounted.ask(options[1].label, null, null, null, null, options[1]);
    const body = JSON.parse(requests[index].body);
    assert.equal(body.question, typed === "Новый вопрос" ? typed : question);
    assert.equal(body.day, typed === "Новый вопрос" ? "2026-12-02" : "2026-12-05");
    assert.equal(body.group, undefined);
    assert.deepEqual(body.scheduleChoice, typed === "ИС-21" || typed === "Новый вопрос"
      ? undefined : { courseId: "db", lessonId: "lesson-2" });
    requests[index].resolve({ answer: "Проверено" });
    await done;
  }
});

test("кнопка методички и ответ «PDF» после перезагрузки сохраняют первоначальный вопрос и выбранный курс", async t => {
  const { mount, requests } = await chatFixture(t);
  const question = "Что сдавать по JOIN?";
  const option = { id: "databases", source: "materials/appendix#section", label: "Дополнение · Сдача",
    formats: ["pdf"], question };
  for (const [index, typed] of [false, true].entries()) {
    const chat = reactive({ id: "test", draft: "", messages: restoreMessages([
      { role: "user", text: "По базам данных" },
      { role: "assistant", question: "По базам данных", day: "2026-12-03", text: "Какой источник использовать?",
        materialOptions: [option] },
    ]) });
    const mounted = mount(chat, "teacher", []);
    t.after(mounted.unmount);
    const done = typed ? mounted.ask("PDF") : mounted.ask(option.label, null, null, chat.messages.at(-1).materialOptions[0]);
    const body = JSON.parse(requests[index].body);
    assert.equal(body.question, question);
    assert.equal(body.materialCourse, option.id);
    assert.equal(body.materialSource, option.source);
    assert.equal(body.day, "2026-12-03");
    requests[index].resolve({ answer: "Сдайте PDF." });
    await done;
  }
});

test("после нового неподготовленного задания публикация не использует предыдущий черновик", async t => {
  const { mount, requests } = await chatFixture(t);
  const firstDraft = crypto.randomUUID();
  for (const options of [[{ lesson: "lesson-2", label: "Второе занятие" }], []]) {
    const chat = reactive({ id: "history", draft: "", messages: restoreMessages([
      { role: "assistant", text: "Черновик первого задания сохранён.", homeworkId: firstDraft },
      { role: "user", text: "Подготовь другое задание" },
      { role: "assistant", text: "Уточните занятие.", homeworkOptions: options },
    ]) });
    const panel = mount(chat, "teacher");
    const pending = panel.ask("Опубликуй");
    const request = requests.at(-1);
    assert.equal(JSON.parse(request.body).homeworkId, undefined);
    request.resolve({ answer: "Сначала подготовьте задание." });
    await pending;
    panel.unmount();
  }
});

test("команда о дедлайне после ответа по источникам использует показанные разделы и версию выбранного ДЗ после перезагрузки", async t => {
  const { mount, requests } = await chatFixture(t);
  const question = "Какой дедлайн практики для ИС-21?";
  const command = "Добавь для ДЗ срок 06.12.2026 18:00. Опубликуй ДЗ.";
  const source = { source_id: "db/p4", document: "Практикум", section: "Практика 4", text: "Срок не указан" };
  const options = [1, 2].map(n => ({ id: crypto.randomUUID(), version: n + 2, label: "Практика " + n }));
  const context = { question, source_ids: [source.source_id] };
  const chat = reactive({ id: "history", draft: "", messages: restoreMessages([
    { role: "assistant", text: "Другой черновик", homeworkId: crypto.randomUUID(), homeworkVersion: 8 },
    { role: "user", text: question },
    { role: "assistant", text: "В методичке срок не указан", sources: [source, source], attachmentId: "attachment" },
  ]) });
  let panel = mount(chat, "teacher");
  const pending = panel.ask(command);
  const sent = JSON.parse(requests[0].body);
  assert.deepEqual(sent.materialContext, context);
  assert.equal(sent.attachmentId, "attachment");
  assert.equal(sent.homeworkId, undefined);
  assert.equal(sent.homeworkVersion, undefined);
  requests[0].resolve({ answer: "Какое задание обновить?", homeworkOptions: options });
  await pending;
  panel.unmount();
  for (const typed of [false, true]) {
    const restored = reactive({ ...chat, messages: restoreMessages(chat.messages) });
    const last = restored.messages.at(-1);
    assert.deepEqual(last.homeworkOptions, options);
    panel = mount(restored, "teacher");
    const picked = typed ? panel.ask("2") : panel.ask(options[1].label, null, last.homeworkOptions[1]);
    const request = requests.at(-1);
    const body = JSON.parse(request.body);
    assert.deepEqual([body.question, body.day, body.materialContext, body.homeworkChoice],
      [command, sent.day, context, { id: options[1].id, version: options[1].version }]);
    assert.equal(body.homeworkId, undefined);
    request.resolve({ answer: "Срок изменён", homeworkId: options[1].id, homeworkVersion: 6 });
    await picked;
    restored.messages = restoreMessages(restored.messages);
    const next = panel.ask("Опубликуй");
    const publish = requests.at(-1);
    assert.deepEqual([JSON.parse(publish.body).homeworkId, JSON.parse(publish.body).homeworkVersion], [options[1].id, 6]);
    publish.resolve({ answer: "Проверьте предпросмотр", homeworkId: options[1].id, homeworkPreviewVersion: 6 });
    await next;
    panel.unmount();
  }
});

test("выбор группы и методички без занятия сохраняет исходную команду и материал после перезагрузки", async t => {
  const { mount, requests } = await chatFixture(t);
  const command = "Установи срок на 6 декабря в 18:00. Опубликуй ДЗ.";
  const day = "2026-12-03";
  const groups = ["Ф-11", "Ф-12"].map(group => ({ group, label: group }));
  const sources = ["Стандартный практикум", "Дополнение"].map((label, i) => ({ source: "physics/" + i, label }));
  const context = { question: "Когда сдавать практику?", course_id: "physics", source_ids: sources.map(o => o.source) };
  for (const mode of ["click", "number", "label"]) {
    const history = [
      { role: "assistant", text: "Старый черновик", homeworkId: crypto.randomUUID(), homeworkVersion: 4 },
      { role: "user", text: command },
      { role: "assistant", text: "Укажите группу", question: command, day, materialContext: context, homeworkOptions: groups },
    ];
    const chat = reactive({ id: "history", draft: "", messages: restoreMessages(history) });
    const choose = (panel, options) => mode === "click" ? panel.ask(options[1].label, options[1].group, options[1])
      : panel.ask(mode === "number" ? "2" : options[1].label);
    let panel = mount(chat, "teacher");
    const groupStep = choose(panel, chat.messages.at(-1).homeworkOptions);
    const groupRequest = requests.at(-1);
    const grouped = JSON.parse(groupRequest.body);
    assert.deepEqual([grouped.question, grouped.day, grouped.group, grouped.materialContext, grouped.homeworkId],
      [command, day, groups[1].group, context, undefined]);
    const offered = sources.map(o => ({ ...o, group: grouped.group }));
    groupRequest.resolve({ answer: "Какую методичку использовать?", homeworkOptions: offered });
    await groupStep;
    panel.unmount();
    chat.messages = restoreMessages(chat.messages);
    panel = mount(chat, "teacher");
    const sourceStep = choose(panel, chat.messages.at(-1).homeworkOptions);
    const request = requests.at(-1);
    const body = JSON.parse(request.body);
    assert.deepEqual([body.question, body.day, body.group, body.materialContext, body.homeworkSource, body.homeworkLesson, body.homeworkId],
      [command, day, groups[1].group, context, sources[1].source, undefined, undefined]);
    request.resolve({ answer: "Готов предпросмотр." });
    await sourceStep;
    panel.unmount();
  }
  const legacy = { source: "physics/1", label: "Дополнение", lesson: null };
  assert.deepEqual(restoreMessages([{ role: "assistant", text: "Какую методичку использовать?", homeworkOptions: [legacy] }])[0].homeworkOptions, [legacy]);
});

test("короткий ответ дополняет дедлайн только непосредственно после уточнения", async t => {
  const { mount, requests } = await chatFixture(t);
  for (const prompt of ["save", "preview"]) {
    const homeworkId = crypto.randomUUID();
    const chat = reactive({ id: "history", draft: "", messages: restoreMessages([
      { role: "assistant", text: "На какое время установить срок?", homeworkId, homeworkVersion: 3, homeworkDeadlinePrompt: prompt },
    ]) });
    const panel = mount(chat, "teacher");
    const pending = panel.ask("в 18:00");
    const request = requests.at(-1);
    const body = JSON.parse(request.body);
    assert.deepEqual([body.homeworkId, body.homeworkVersion, body.homeworkDeadlinePrompt], [homeworkId, 3, prompt]);
    request.resolve({ answer: "Срок сохранён", homeworkId, homeworkVersion: 4 });
    await pending;
    const next = panel.ask("в 19:00");
    const following = requests.at(-1);
    assert.equal(JSON.parse(following.body).homeworkDeadlinePrompt, undefined);
    following.resolve({ answer: "О каком времени речь?" });
    await next;
    panel.unmount();
  }
});

test("выбор группы для объявления продолжает исходный запрос без ссылки на старое задание", async t => {
  const { mount, requests } = await chatFixture(t);
  const question = "Составь объявление для группы";
  const option = { courseId: "algebra", group: "А-11", label: "Алгебра · А-11" };
  const chat = reactive({ id: "history", draft: "", messages: restoreMessages([
    { role: "assistant", text: "Черновик готов", homeworkId: crypto.randomUUID() },
    { role: "user", text: question },
    { role: "assistant", question, day: "2026-12-03", text: "Выберите получателя", announcementOptions: [option] },
  ]) });
  const panel = mount(chat, "teacher");
  t.after(panel.unmount);
  const done = panel.ask(option.label, option.group, null, null, option);
  const sent = JSON.parse(requests[0].body);
  assert.deepEqual([sent.question, sent.day, sent.announcementCourse, sent.group, sent.homeworkId],
    [question, "2026-12-03", "algebra", "А-11", undefined]);
  requests[0].resolve({ answer: "Объявление сохранено", homeworkId: crypto.randomUUID(), homeworkKind: "announcement", homeworkPreviewVersion: 1 });
  await done;
  assert.equal(restoreMessages(chat.messages).at(-1).homeworkKind, "announcement");
});

test("старые ответы шлюза восстанавливают код только при сохранённом запросе", () => {
  const service = { role: "service", request: { model: small, question: "Вопрос" } };
  for (const text of ["Сбой на стороне конкурсного API. Повторите запрос позже.", "Выбранная модель недоступна. Попробуйте другую модель."]) {
    const saved = { ...service, text };
    assert.deepEqual(restoreMessages([saved]), [{ ...saved, code: "provider_unavailable" }]);
    for (const other of [{ ...saved, stopped: true }, { ...saved, request: undefined }, { ...saved, code: "storage_unavailable" }]) {
      assert.deepEqual(restoreMessages(restoreMessages([other])), [other]);
    }
  }
});

test("при потере сети код недоступности провайдера не добавляется", () => {
  const saved = { role: "service", text: "Нет связи с сервером. Проверьте соединение и повторите запрос.",
    request: { question: "Вопрос", model: small } };
  assert.deepEqual(restoreMessages([saved]), [saved]);
});

test("pagehide прерывает запрос и сохраняет контекст повтора", async t => {
  const { mount, requests, writes, tab } = await chatFixture(t);
  const chat = reactive({ id: "one", modelId: workstationModel, messages: [], draft: "", busy: false });
  const panel = mount(chat, "teacher", [], mixed);
  t.after(panel.unmount);
  const pending = panel.ask("Что у меня сегодня?");

  tab.dispatchEvent(new Event("pagehide"));
  const aborted = requests[0].signal.aborted;
  requests[0].reject(new Error("Запрос прерван."));
  await pending;
  assert.equal(aborted, true);
  assert.equal(chat.messages.at(-1).text, "Ответ прервался при обновлении страницы.");
  assert.deepEqual(writes.at(-1), ["one", false, "service"]);
  assert.equal(chat.messages[0].pending, undefined);
  assert.equal(chat.draft, "");
});

test("перезагрузка прерывает запрос даже после переключения чата и сохраняет контекст повтора", async t => {
  const { mount, requests, writes, tab } = await chatFixture(t);
  const chat = reactive({ id: "one", subjectId: "db", modelId: workstationModel, messages: [], draft: "", busy: false });
  const first = mount(chat, "teacher", [], mixed);
  const pending = first.ask("Что у меня сегодня?");
  const original = JSON.parse(requests[0].body);
  first.unmount();
  assert.equal(requests[0].signal.aborted, false);

  tab.dispatchEvent(new Event("beforeunload", { cancelable: true }));
  requests[0].reject(new Error("Нет связи с сервером. Проверьте соединение и повторите запрос."));
  await pending;
  assert.equal(requests[0].signal.aborted, true);
  chat.messages = restoreMessages(JSON.parse(JSON.stringify(chat.messages)));
  assert.equal(chat.messages.at(-1).text, "Ответ прервался при обновлении страницы.");
  assert.deepEqual(writes.at(-1), ["one", false, "service"]);
  assert.equal(chat.busy, false);
  assert.equal(chat.draft, "");

  const reopened = mount(chat, "teacher", [], mixed);
  t.after(reopened.unmount);
  const retry = reopened.retry();
  assert.deepEqual(JSON.parse(requests[1].body), original);
  requests[1].resolve({ answer: "Занятий нет." });
  await retry;
  tab.dispatchEvent(new Event("pagehide"));
  assert.equal(requests[1].signal.aborted, false);
  assert.deepEqual(chat.messages.map(message => message.text), ["Что у меня сегодня?", "Занятий нет."]);
});

test("отмена ухода со страницы сохраняет обычную диагностику ошибки запроса", async t => {
  const { mount, requests, tab } = await chatFixture(t);
  const chat = reactive({ id: "one", modelId: workstationModel, messages: [], draft: "", busy: false });
  const panel = mount(chat, "teacher", [], mixed);
  t.after(panel.unmount);
  const pending = panel.ask("Что у меня сегодня?");
  tab.addEventListener("beforeunload", event => event.preventDefault(), { once: true });
  tab.dispatchEvent(new Event("beforeunload", { cancelable: true }));
  const error = "Нет связи с сервером. Проверьте соединение и повторите запрос.";
  requests[0].reject(new Error(error));
  await pending;
  assert.equal(chat.messages.at(-1).text, error);
  assert.equal(requests[0].signal.aborted, false);
});

test("после сбоя конкурсного API доступны отдельные кнопки повтора на ПК и в облаке", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: ChatPanel } = await vite.ssrLoadModule("/src/components/ChatPanel.vue");
  const failure = { role: "service", text: "Сбой", request: { question: "Вопрос", model: small }, code: "provider_unavailable" };
  const page = (message, directory = mixed, guest = false) => renderToString(h(ChatPanel, {
    profile: { guest }, directory, chat: { id: "one", draft: "", messages: [message], modelId: workstationModel }, persist() {}, request() {},
  }));
  const cloudFailure = await page(failure);
  assert.match(cloudFailure, />Ответить на ПК<\/button>/);
  assert.match(cloudFailure, />Повторить через конкурсный API<\/button>/);
  for (const html of [await page({ ...failure, request: { ...failure.request, model: workstationModel } }),
    await page({ ...failure, code: undefined }), await page({ ...failure, stopped: true }), await page(failure, models),
    await page({ ...failure, request: { ...failure.request, attachmentName: "Задание.pdf" } }), await page(failure, mixed, true)]) {
    assert.doesNotMatch(html, />Ответить на ПК<\/button>/);
  }
});

test("повтор на ПК сохраняет исходный запрос и привязки после перезагрузки и переноса чата", async t => {
  const { mount, requests } = await chatFixture(t);
  const homeworkId = crypto.randomUUID();
  const chat = reactive({ id: "one", subjectId: "math", modelId: large, draft: "", messages: restoreMessages([
    { role: "assistant", text: "Задание готово", attachmentId: "document-ref", homeworkId },
  ]) });
  const first = mount(chat, "teacher", [], mixed);
  const pending = first.ask("Публикуй");
  const sent = JSON.parse(requests[0].body);
  assert.equal(sent.homeworkId, homeworkId);
  assert.equal(sent.question, "Публикуй");
  const failure = Object.assign(new Error("Модель недоступна"), { code: "provider_unavailable" });
  requests[0].reject(failure);
  await pending;
  first.unmount();
  chat.messages = restoreMessages(JSON.parse(JSON.stringify(chat.messages)));
  assert.equal(chat.messages.at(-1).code, "provider_unavailable");
  chat.subjectId = "other";
  const resumed = mount(chat, "teacher", [], mixed);
  t.after(resumed.unmount);
  chat.modelId = workstationModel;
  assert.equal(requests.length, 1);
  const same = resumed.retry(false);
  assert.deepEqual(JSON.parse(requests[1].body), sent);
  assert.equal(chat.modelId, large);
  assert.deepEqual(restoreMessages(JSON.parse(JSON.stringify(chat.messages))).at(-1).request, sent);
  requests[1].reject(failure);
  await same;
  const local = resumed.retry(true);
  const routed = { ...sent, model: workstationModel };
  assert.deepEqual(JSON.parse(requests[2].body), routed);
  assert.equal(chat.modelId, workstationModel);
  assert.deepEqual(restoreMessages(JSON.parse(JSON.stringify(chat.messages))).at(-1).request, routed);
  requests[2].resolve({ answer: "Готово." });
  await local;
  assert.equal(chat.modelId, workstationModel);
  assert.deepEqual(chat.messages.map(m => m.role), ["assistant", "user", "assistant"]);
});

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

test("подтверждение конкурсной проверки повторяет отправку SQL без дублирования сообщения", async t => {
  const { mount, requests } = await chatFixture(t);
  const file = new File(["SELECT 'a;b';"], "решение.sql");
  const chat = reactive({ id: "one", modelId: small, draft: "", messages: [], draftFile: file });
  const panel = mount(chat, "teacher", [], mixed);
  t.after(panel.unmount);
  const first = panel.ask("Проверь ДЗ");
  await new Promise(resolve => setImmediate(resolve));
  const original = JSON.parse(requests[0].body);
  assert.equal(original.synthetic, undefined);
  requests[0].reject(Object.assign(new Error("Подтвердите отправку."), { code: "synthetic_work_required" }));
  await first;
  const retry = panel.retry(false, true);
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(JSON.parse(requests[1].body), { ...original, synthetic: true });
  requests[1].resolve({ answer: "Добавьте второй запрос.", attachmentId: "work-ref" });
  await retry;
  assert.deepEqual(chat.messages.map(message => message.text), ["Проверь ДЗ", "Добавьте второй запрос."]);
  const followup = panel.ask("Какой именно?");
  const next = JSON.parse(requests[2].body);
  assert.equal(next.attachmentId, "work-ref");
  assert.equal(next.synthetic, undefined);
  requests[2].resolve({ answer: "Запрос с LEFT JOIN." });
  await followup;
});

test("вкладка проверки предлагает задание из предыдущего сообщения чата", async t => {
  const { mount, requests } = await chatFixture(t);
  const homeworkId = crypto.randomUUID();
  const assignment = { role: "assistant", text: "Практика готова.", homeworkId };
  for (const [messages, expected] of [
    [[assignment], homeworkId],
    [[assignment, { role: "assistant", text: "Перешли к другой теме." }], undefined],
  ]) {
    const chat = reactive({ id: crypto.randomUUID(), modelId: small, draft: "", messages: [...messages],
      draftFile: new File(["SELECT 1;"], "решение.sql") });
    const panel = mount(chat, "teacher", [], mixed);
    t.after(panel.unmount);
    const pending = panel.ask("Проверь ДЗ");
    await new Promise(resolve => setImmediate(resolve));
    const request = requests.at(-1);
    const body = JSON.parse(request.body);
    assert.equal(body.homeworkId, homeworkId);
    assert.equal(body.attachmentHomeworkId, expected);
    request.resolve({ answer: "Отзыв в чате." });
    await pending;
  }
});

test("после проверки вложения срок относится к проверенному заданию или требует выбора", async t => {
  const { mount, requests } = await chatFixture(t);
  const oldId = crypto.randomUUID(), reviewedId = crypto.randomUUID();
  for (const bound of [true, false]) {
    const chat = reactive({ id: crypto.randomUUID(), draft: "", draftFile: new File(["SELECT 1;"], "работа.sql"),
      messages: [{ role: "assistant", text: "Черновик A.", homeworkId: oldId, homeworkVersion: 4 }] });
    const original = mount(chat, "teacher");
    const pending = original.ask("Проверь вложенную работу по другому заданию.");
    await new Promise(resolve => setImmediate(resolve));
    const review = requests.at(-1);
    assert.equal(JSON.parse(review.body).attachmentHomeworkId, oldId);
    review.resolve({ answer: bound ? "Проверка по заданию Б готова." : "К какому заданию относится работа?",
      attachmentId: "work-ref", ...(bound ? { homeworkId: reviewedId, homeworkVersion: 2 } : { homeworkReviewUnbound: true }) });
    await pending;
    original.unmount();
    chat.messages = restoreMessages(JSON.parse(JSON.stringify(chat.messages)));
    const panel = mount(chat, "teacher");
    const followup = panel.ask("Установи срок на 6 декабря в 18:00.");
    const request = requests.at(-1);
    const body = JSON.parse(request.body);
    assert.equal(body.attachmentId, "work-ref");
    assert.deepEqual([body.homeworkId, body.attachmentHomeworkId, body.homeworkVersion, body.homeworkReviewUnbound],
      bound ? [reviewedId, reviewedId, 2, undefined] : [undefined, undefined, undefined, true]);
    request.resolve({ answer: "Ответ на запрос." });
    await followup;
    const next = panel.ask("Какой срок?");
    const after = requests.at(-1);
    assert.equal(JSON.parse(after.body).homeworkId, bound ? reviewedId : undefined);
    assert.equal(JSON.parse(after.body).homeworkReviewUnbound, undefined);
    after.resolve({ answer: "Проверено." });
    await next;
    panel.unmount();
  }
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
