import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import test from "node:test";
import { createRenderer, h, markRaw, nextTick, ref } from "vue";
import { build } from "vite";
import vue from "@vitejs/plugin-vue";

// Keep App, ChatSidebar and the history store real. The unrelated screens only expose which route is active.
async function sidebarApp(entry = "src/App.vue", screenOverrides = {}) {
  const screens = {
    ChatPanel: '<script setup>defineProps(["chat"])</script><template><h1 :data-active-chat="chat.id">Чат</h1></template>',
    PresentationChat: '<template><h1>Чат презентации</h1></template>',
    AccountView: '<template><h1 id="account-heading">Кабинет</h1></template>',
    AppearanceControls: "<template><span /></template>",
    MathFormula: "<template><span /></template>",
    ...screenOverrides,
  };
  const stubs = { name: "sidebar-test-screens", enforce: "pre", load(id) {
    return screens[id.split(/[/\\]/).pop().replace(/\.vue$/, "")];
  } };
  const root = fileURLToPath(new URL("../", import.meta.url));
  const bundle = await build({ root, configFile: false, logLevel: "silent", plugins: [stubs, vue()],
    build: { write: false, minify: false, lib: { entry, formats: ["es"] }, rolldownOptions: { external: ["vue"], output: { codeSplitting: false } } } });
  const chunk = bundle[0].output.find(file => file.isEntry);
  const code = chunk.code.replace(/from ["']vue["']/g, "from " + JSON.stringify(import.meta.resolve("vue")));
  return (await import("data:text/javascript;base64," + Buffer.from(code).toString("base64"))).default;
}

function find(node, predicate) {
  if (predicate(node)) return node;
  for (const child of node.children) {
    const match = find(child, predicate);
    if (match) return match;
  }
}
function renderedText(node) {
  if (node.attrs.hidden || node.style.display === "none" || /\bsr-only\b/.test(node.attrs.class || "")) return "";
  return node.text + node.children.map(renderedText).join("");
}
function element(tag) {
  return markRaw({ tag, children: [], attrs: {}, style: {}, text: "",
    addEventListener() {},
    focus() { document.activeElement = this; },
    closest(tag) { let node = this; while (node && node.tag !== tag) node = node.parent; return node; },
    contains(node) { while (node && node !== this) node = node.parent; return node === this; },
    scrollIntoView() { this.scrolledIntoView = true; },
    querySelector(selector) {
      const key = selector.match(/^\[([\w-]+)\]$/)?.[1];
      return key ? find(this, n => key in n.attrs) : null;
    },
    showModal() { this.open = true; }, close() { this.open = false; this.attrs.onClose?.(); },
  });
}
function insert(node, parent, anchor) {
  if (node.parent) node.parent.children.splice(node.parent.children.indexOf(node), 1);
  node.parent = parent;
  const index = parent.children.indexOf(anchor);
  parent.children.splice(index < 0 ? parent.children.length : index, 0, node);
}
const renderer = createRenderer({
  createElement: element, createText: text => ({ ...element("#text"), text }), createComment: () => element("#comment"),
  insert, remove(node) { node.parent.children.splice(node.parent.children.indexOf(node), 1); },
  parentNode: node => node.parent, nextSibling: node => node.parent.children[node.parent.children.indexOf(node) + 1],
  patchProp(node, key, _, value) {
    if (value == null) delete node.attrs[key];
    else node.attrs[key] = value;
  },
  setText(node, text) { node.text = text; }, setElementText(node, text) { node.text = text; node.children = []; }, setScopeId() {},
  insertStaticContent(_, parent, anchor) { const node = element("#static"); insert(node, parent, anchor); return [node, node]; },
});
const settle = async () => { await new Promise(resolve => setImmediate(resolve)); await nextTick(); };
function storage() {
  const values = new Map();
  return { getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, String(value)), removeItem: key => values.delete(key) };
}

function browserWindow(matches = () => false) {
  const tab = new EventTarget();
  const entries = [{ url: new URL("https://teacher.example/"), state: null }];
  let index = 0;
  Object.defineProperty(tab, "location", { get: () => entries[index].url });
  tab.matchMedia = query => Object.assign(new EventTarget(), { matches: matches(query) });
  tab.history = {
    get state() { return entries[index].state; },
    replaceState(state, _, url) { entries[index] = { state, url: new URL(url) }; },
    pushState(state, _, url) { entries.splice(index + 1, entries.length, { state, url: new URL(url) }); index++; },
    go(offset) {
      if (!entries[index + offset]) return;
      index += offset;
      tab.dispatchEvent(Object.assign(new Event("popstate"), { state: entries[index].state }));
    },
  };
  return tab;
}

const chatDragType = "application/x-teaching-assistant-chat";

function dragData(entries = []) {
  const items = new Map(entries);
  return {
    effectAllowed: "uninitialized", dropEffect: "none", protected: false,
    get types() { return [...items.keys()]; },
    setData(type, value) { items.set(type, value); },
    getData(type) { return this.protected ? "" : items.get(type) || ""; },
  };
}

function dragEvent(node, type, dataTransfer, relatedTarget = null) {
  const event = { type, target: node, currentTarget: node, relatedTarget, dataTransfer, defaultPrevented: false,
    preventDefault() { this.defaultPrevented = true; }, stopPropagation() {} };
  const handler = node.attrs["on" + type[0].toUpperCase() + type.slice(1)];
  assert.equal(typeof handler, "function", type + " должен быть подключён к элементу");
  // Browsers expose the MIME types during hover, but expose the contents only at start/drop.
  dataTransfer.protected = !["dragstart", "drop"].includes(type);
  try { handler(event); } finally { dataTransfer.protected = false; }
  return event;
}

const highlighted = node => String(node.attrs.class || "").split(/\s+/).includes("is-drop-target");
const byClass = (root, name) => find(root, node => String(node.attrs.class || "").split(/\s+/).includes(name));

test("предпросмотр и опубликованная карточка безопасно форматируют условие задания", async t => {
  const [Publication, Workspace] = await Promise.all([
    sidebarApp("src/components/HomeworkPublication.vue"), sidebarApp("src/components/HomeworkWorkspace.vue"),
  ]);
  const id = crypto.randomUUID();
  const assignment = { id, version: 1, title: "Практика по JOIN", courseId: "db", course: "Базы данных", group: "ИС-21",
    body: "# Порядок работы\n\n1. Выполните запрос.\n\n## Пример\n\n| Тип | Таблица |\n| --- | --- |\n| INNER | students |\n\n<img src=x onerror=alert(1)> [опасная ссылка](javascript:alert(1))",
    dueAt: "2026-12-06T18:00:00+09:00", publicationId: id, format: ".sql", sourceIds: [],
    criteria: [{ title: "Запрос", max: 6 }, { title: "Пояснение", max: 4 }] };
  const previousWindow = globalThis.window;
  globalThis.window = browserWindow();
  t.after(() => { if (previousWindow === undefined) delete globalThis.window; else globalThis.window = previousWindow; });
  for (const [component, props, heading, published] of [
    [Publication, { preview: { assignment, token: "token" }, call: async () => ({}) }, 4, false],
    [Workspace, { selected: id, courses: [], models: [], call: async () => ({ assignment, sources: [], reviews: [] }) }, 3, true],
  ]) {
    const tree = element("root");
    const app = renderer.createApp(component, props);
    app.mount(tree);
    try {
      await settle();
      assert.ok(find(tree, node => node.tag === `h${heading}` && renderedText(node) === "Порядок работы"));
      assert.ok(find(tree, node => node.tag === `h${heading + 1}` && renderedText(node) === "Пример"));
      assert.ok(find(tree, node => node.tag === "ol"));
      const table = find(tree, node => node.tag === "table");
      assert.ok(table);
      assert.match(renderedText(table), /INNERstudents/);
      assert.match(renderedText(tree), /<img src=x onerror=alert\(1\)>/);
      assert.equal(find(tree, node => node.tag === "img" || node.attrs.href?.startsWith("javascript:")), undefined);
      assert.match(renderedText(tree), /6 б\./);
      assert.match(renderedText(tree), /4 б\./);
      if (published) assert.match(renderedText(tree), /10 б\./);
    } finally {
      app.unmount();
    }
  }
});

test("предпросмотр объявления после конфликта показывает новую версию до отдельного подтверждения", async t => {
  const Dialog = await sidebarApp("src/components/HomeworkPublication.vue");
  const original = { id: crypto.randomUUID(), kind: "announcement", version: 1, title: "Консультация",
    course: "Алгебра", group: "А-11", body: "Встречаемся в аудитории", announcementDate: "9 декабря" };
  const current = { ...original, version: 2, body: "Консультация перенесена в библиотеку" };
  const actions = [];
  let published;
  const app = renderer.createApp(Dialog, { preview: { assignment: original, token: "old" },
    async call(action, fields) {
      actions.push([action, fields]);
      if (action === "confirm" && fields.token === "old")
        throw Object.assign(new Error("Проверьте актуальную версию."), { status: 409, code: "homework_conflict" });
      if (action === "detail") return { assignment: current };
      if (action === "preview") return { assignment: current, token: "new" };
      if (action === "confirm" && fields.token === "new") return { assignment: { ...current, publicationId: original.id } };
      throw new Error("Неожиданное действие " + action);
    }, onPublished(value) { published = value; } });
  const tree = element("root");
  app.mount(tree);
  t.after(() => app.unmount());
  const button = name => find(tree, node => node.tag === "button" && renderedText(node) === name);
  assert.match(renderedText(tree), /Версия 1/);
  for (const text of [original.group, original.course, original.body, original.announcementDate])
    assert.ok(renderedText(tree).includes(text));
  assert.doesNotMatch(renderedText(tree), /Формат сдачи|Критерии/);
  await button("Опубликовать для А-11").attrs.onClick();
  await nextTick();
  assert.equal(published, undefined);
  await button("Открыть актуальную версию").attrs.onClick();
  await nextTick();
  assert.match(renderedText(tree), /Версия 2/);
  assert.ok(renderedText(tree).includes(current.body));
  assert.equal(published, undefined);
  await button("Опубликовать для А-11").attrs.onClick();
  assert.equal(published.publicationId, original.id);
  assert.deepEqual(actions, [
    ["confirm", { id: original.id, version: 1, token: "old" }], ["detail", { id: original.id }],
    ["preview", { id: original.id, version: 2 }], ["confirm", { id: original.id, version: 2, token: "new" }],
  ]);
});

test("смена профиля сбрасывает каталог и не показывает запоздалое расписание прежнего владельца", async t => {
  const App = await sidebarApp("src/App.vue", {
    ChatPanel: '<script setup>defineProps(["courses"])</script><template><span data-courses>{{ courses.map(c => c.name).join() }}</span></template>',
    AccountView: `<script setup>defineProps(["action"])</script><template><button data-login @click="action('login', {})">Войти</button></template>`,
  });
  const tree = element("root");
  const prior = { window: globalThis.window, document: globalThis.document, localStorage: globalThis.localStorage, sessionStorage: globalThis.sessionStorage };
  globalThis.window = browserWindow();
  globalThis.document = { querySelector: () => null };
  globalThis.localStorage = storage();
  globalThis.sessionStorage = storage();
  let owner = "Альфа", releaseWorkspace, releaseWeek;
  const snapshots = [], weeks = [];
  const account = () => ({ profile: { id: owner, displayName: owner, guest: false }, chats: [] });
  t.mock.method(globalThis, "fetch", async url => {
    if (url === "/api/account/login") owner = "Бета";
    if (url === "/api/account" || url === "/api/account/login") return Response.json(account());
    if (url === "/api/workspace") {
      snapshots.push(owner);
      const data = { day: "2026-12-02", now: "2026-12-02T08:00:00+09:00", courses: [{ id: owner, name: owner }] };
      if (owner === "Бета") await new Promise(resolve => { releaseWorkspace = resolve; });
      return Response.json(data);
    }
    assert.equal(url, "/api/calendar?start=2026-11-30&days=7");
    weeks.push(owner);
    const lesson = { course: owner, course_id: owner, group: "ИС-21", start: "2026-12-02T09:00+09:00", end: "2026-12-02T10:30+09:00" };
    if (owner === "Бета") await new Promise(resolve => { releaseWeek = resolve; });
    return Response.json({ lessons: [lesson] });
  });
  const app = renderer.createApp(App);
  t.after(() => {
    app.unmount();
    for (const [key, value] of Object.entries(prior)) {
      if (value === undefined) delete globalThis[key]; else globalThis[key] = value;
    }
  });
  app.mount(tree);
  await settle();
  const by = key => find(tree, node => key in node.attrs);
  const slot = () => by("data-mini-slot")?.attrs.title;
  assert.equal(by("data-courses").text, "Альфа");
  assert.match(slot(), /Альфа/);
  find(tree, n => n.attrs["aria-label"]?.startsWith("Личный кабинет")).attrs.onClick();
  await settle();
  by("data-login").attrs.onClick();
  await settle();
  assert.equal(slot(), undefined);
  assert.deepEqual(snapshots, ["Альфа", "Бета"]);
  releaseWorkspace();
  await settle();
  assert.equal(typeof releaseWeek, "function");

  owner = "Гамма"; // Another tab switched profiles while Бета's calendar request was outstanding.
  window.dispatchEvent(Object.assign(new Event("storage"), { key: "teaching-assistant.session-event" }));
  await settle();
  releaseWeek();
  await settle();
  assert.deepEqual(weeks, ["Альфа", "Бета", "Гамма"]);
  assert.equal(by("data-courses").text, "Гамма");
  assert.match(slot(), /Гамма/);
});

test("после полуночи календарь и новый вопрос получают новый день, уточнение в чате сохраняет день исходного вопроса", async t => {
  const App = await sidebarApp("src/App.vue", {
    ChatPanel: undefined, // Use the real panel and its /api/ask request.
    Composer: `<script setup>defineEmits(["send"])</script>
      <template><button data-ask @click="$emit('send', 'Какие занятия сегодня?')">Спросить</button></template>`,
    AssistantReply: '<script setup>defineProps(["text"])</script><template><p>{{ text }}</p></template>',
  });
  const tree = element("root"), requests = [], weeks = [];
  const clock = { day: "2027-01-03", now: "2027-01-03T14:59:30Z", clockMode: "live" };
  let clientTime = Date.UTC(2032, 5, 20);
  t.mock.method(Date, "now", () => clientTime);
  const prior = { window: globalThis.window, document: globalThis.document, localStorage: globalThis.localStorage, sessionStorage: globalThis.sessionStorage };
  globalThis.window = browserWindow();
  globalThis.document = Object.assign(new EventTarget(), { visibilityState: "visible", activeElement: null });
  globalThis.localStorage = storage();
  globalThis.sessionStorage = storage();
  let saved, reply;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url === "/api/workspace") return Response.json({ ...clock, courses: [] });
    if (url === "/api/account") return Response.json({ profile: { id: "test-teacher", guest: false }, chats: [] });
    if (url.startsWith("/api/calendar?")) { weeks.push(url); return Response.json({ lessons: [] }); }
    const payload = JSON.parse(options.body);
    if (url === "/api/ask") {
      requests.push(payload);
      return new Promise(resolve => { reply = data => resolve(Response.json(data)); });
    }
    assert.equal(url, "/api/chats/save");
    saved = { ...payload, revision: payload.revision + 1, updatedAt: new Date().toISOString() };
    return Response.json({ chat: saved });
  });
  const app = renderer.createApp(App);
  t.after(() => {
    app.unmount();
    for (const [key, value] of Object.entries(prior)) {
      if (value === undefined) delete globalThis[key]; else globalThis[key] = value;
    }
  });
  app.mount(tree);
  await settle();
  const ask = () => find(tree, node => "data-ask" in node.attrs).attrs.onClick();
  const current = () => find(tree, node => "data-mini-today-line" in node.attrs)?.attrs["data-day"];
  assert.equal(current(), "2027-01-03");
  ask();
  await settle();
  assert.equal(saved.messages.at(-1).pending.day, "2027-01-03");
  clientTime += 60_000;
  window.dispatchEvent(new Event("focus"));
  await settle();
  assert.equal(current(), "2027-01-04");
  assert.equal(renderedText(find(tree, node => "data-mini-clock" in node.attrs)), "Сейчас 00:00");
  assert.ok(weeks.includes("/api/calendar?start=2027-01-04&days=7"));
  reply({ answer: "Какая группа?", choices: ["ИС-21"] });
  await settle();
  find(tree, node => node.tag === "button" && node.text === "ИС-21").attrs.onClick();
  await settle();
  reply({ answer: "Занятий нет." });
  await settle();
  ask();
  await settle();
  reply({ answer: "Сегодня две пары." });
  await settle();
  assert.deepEqual(requests.map(({ day, group }) => [day, group]), [
    ["2027-01-03", undefined], ["2027-01-03", "ИС-21"], ["2027-01-04", undefined],
  ]);
  assert.deepEqual(saved.messages.filter(m => m.role === "assistant").map(m => m.day),
    ["2027-01-03", "2027-01-03", "2027-01-04"]);
});

test("предметы и удаление работают из боковой панели на компьютере и телефоне", async () => {
  const App = await sidebarApp();
  for (const mobile of [false, true]) {
    const host = element("root");
    globalThis.window = browserWindow(() => mobile);
    globalThis.sessionStorage = storage();
    globalThis.localStorage = storage();
    const attr = (key, value) => find(host, n => value === undefined ? key in n.attrs : n.attrs[key] === value);
    globalThis.document = { activeElement: null, getElementById: id => attr("id", id), querySelector: selector => selector === "#chat-sidebar"
      ? attr("id", "chat-sidebar") : find(host, n => n.tag === "h1") };
    const oldChat = { id: "lecture", title: "План лекции", subjectId: null, revision: 1,
      updatedAt: "2026-11-27T09:00:00Z", messages: [{ role: "user", text: "План лекции" }] };
    const api = { "/api/account": { profile: { id: "guest", guest: true }, chats: [oldChat], subjects: [] },
      "/api/workspace": { courses: [] } };
    const writes = [];
    globalThis.fetch = async (url, options) => {
      if (url in api) return Response.json(api[url]);
      assert.equal(options.headers["X-Account-Id"], "guest");
      const data = JSON.parse(options.body);
      writes.push([url, data]);
      if (url === "/api/subjects/create") return Response.json({ subject: data });
      if (url === "/api/subjects/rename") {
        if (data.expectedName === "Алгебра") return Response.json({
          error: "Название изменилось", code: "subject_conflict", subject: { id: data.id, name: "Линейная алгебра" },
        }, { status: 409 });
        return Response.json({ subject: { id: data.id, name: data.name } });
      }
      if (url === "/api/chats/rename") return Response.json({ chat: { ...oldChat, title: data.title, revision: 2 } });
      if (url === "/api/chats/save") return Response.json({ chat: { ...data, revision: data.revision + 1, updatedAt: oldChat.updatedAt } });
      assert.equal(url, "/api/chats/delete");
      return Response.json({ id: data.id, deleted: true });
    };
    const app = renderer.createApp(App);
    app.mount(host);
    await settle();
    const click = async node => {
      assert.ok(node?.attrs.onClick, "У элемента должен быть обработчик нажатия");
      node.focus();
      node.attrs.onClick({ currentTarget: node, target: node });
      await settle();
    };
    const dialog = () => find(host, n => n.tag === "dialog" && n.attrs["aria-labelledby"] === "history-action-heading");
    const submit = async () => {
      find(dialog(), n => n.tag === "form").attrs.onSubmit({ preventDefault() {} });
      await settle();
    };
    const openDrawer = async () => {
      if (mobile && !attr("id", "chat-sidebar").open) await click(attr("aria-label", "Открыть историю чатов и личный кабинет"));
    };
    try {
      await openDrawer();
      await click(attr("data-create-subject"));
      assert.ok(dialog().open);
      assert.equal(document.activeElement, attr("id", "subject-name"));
      assert.ok(find(dialog(), n => n.attrs.type === "submit").attrs.disabled);
      attr("id", "subject-name").attrs.onInput({ target: { value: "  Алгебра  " } });
      await nextTick();
      await submit();
      assert.equal(dialog(), undefined);
      const subject = writes[0][1];
      assert.equal(subject.name, "Алгебра");
      assert.equal(JSON.parse(sessionStorage.getItem("teaching-assistant.active-chat.v2")).subjectId, subject.id);

      await openDrawer();
      await click(attr("data-rename-subject", subject.id));
      const subjectName = attr("id", "subject-name");
      assert.equal(subjectName.attrs.value, "Алгебра");
      assert.ok(find(dialog(), n => n.attrs.type === "submit").attrs.disabled);
      subjectName.attrs.onInput({ target: { value: "  Математика  " } });
      await nextTick();
      await submit();
      assert.ok(dialog().open);
      assert.match(attr("role", "alert").text, /Линейная алгебра/);
      assert.equal(subjectName.attrs.value.trim(), "Математика");
      await submit();
      assert.deepEqual(writes.at(-1), ["/api/subjects/rename", { id: subject.id, name: "Математика", expectedName: "Линейная алгебра" }]);
      assert.match(renderedText(find(host, n => n.attrs.class?.includes("subject-identity"))), /Математика/);
      assert.equal(dialog(), undefined);
      await click(attr("data-leave-subject"));
      assert.equal(JSON.parse(sessionStorage.getItem("teaching-assistant.active-chat.v2")).subjectId, null);
      await openDrawer();
      await click(attr("data-open-subject", subject.id));
      assert.equal(window.location.searchParams.get("subject"), subject.id);
      assert.equal(renderedText(find(host, n => n.attrs.class?.includes("subject-identity"))), "Математика");
      await openDrawer();
      assert.equal(attr("data-chat-actions", oldChat.id), undefined);
      await click(attr("data-leave-subject"));
      await openDrawer();

      await click(attr("data-chat-actions", oldChat.id));
      await click(attr("data-rename-chat", oldChat.id));
      const chatName = attr("id", "chat-name");
      assert.equal(chatName.attrs.value, oldChat.title);
      assert.equal(String(chatName.attrs.maxlength), "200");
      chatName.attrs.onInput({ target: { value: "   " } });
      await nextTick();
      assert.ok(find(dialog(), n => n.attrs.type === "submit").attrs.disabled);
      chatName.attrs.onInput({ target: { value: "План семинара" } });
      await nextTick();
      await submit();
      assert.deepEqual(writes.at(-1), ["/api/chats/rename", { id: oldChat.id, title: "План семинара", expectedTitle: oldChat.title }]);
      assert.ok(attr("title", "План семинара"));
      assert.equal(JSON.parse(sessionStorage.getItem("teaching-assistant.active-chat.v2")).subjectId, null);
      await click(attr("data-chat-actions", oldChat.id));
      await click(attr("data-move-chat", oldChat.id));
      const destination = attr("id", "chat-destination");
      destination.attrs.onChange({ target: { value: subject.id } });
      await nextTick();
      await submit();
      assert.deepEqual([writes.at(-1)[0], writes.at(-1)[1].subjectId], ["/api/chats/save", subject.id]);
      assert.equal(attr("data-chat-actions", oldChat.id), undefined);
      await click(attr("data-open-subject", subject.id));
      await openDrawer();
      await click(attr("data-chat-actions", oldChat.id));
      await click(attr("data-delete-chat", oldChat.id));
      assert.equal(document.activeElement.text, "Отмена");
      assert.ok(attr("id", "history-action-detail").text.includes("План семинара"));
      const countBeforeCancel = writes.length;
      await click(document.activeElement);
      assert.equal(dialog(), undefined);
      assert.equal(writes.length, countBeforeCancel);
      if (mobile) assert.ok(attr("id", "chat-sidebar").open);
      await click(attr("data-chat-actions", oldChat.id));
      await click(attr("data-delete-chat", oldChat.id));
      await submit();
      assert.deepEqual(writes.at(-1), ["/api/chats/delete", { id: oldChat.id, revision: 3 }]);
      assert.equal(attr("data-delete-chat", oldChat.id), undefined);
    } finally { app.unmount(); }
  }
});

test("перетаскивание в закрытые предметы и обратно сохраняет принадлежность и оставляет активный чат открытым", async t => {
  const App = await sidebarApp();
  const savedGlobals = Object.fromEntries(["document", "window", "sessionStorage", "localStorage", "fetch"]
    .map(key => [key, Object.getOwnPropertyDescriptor(globalThis, key)]));
  let host, app;
  t.after(() => {
    app?.unmount();
    for (const [key, descriptor] of Object.entries(savedGlobals)) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
  });
  globalThis.window = browserWindow();
  globalThis.sessionStorage = storage();
  globalThis.localStorage = storage();
  globalThis.document = { activeElement: null, getElementById: () => null, querySelector: () => null };
  const rows = ["stay", "notes"].map(id => ({ id, title: id, subjectId: null, revision: 1, modelId: "demo",
    updatedAt: "2026-12-02T09:00:00Z", messages: [{ role: "user", text: id }] }));
  const subjects = [{ id: "db", name: "Базы данных" }, { id: "math", name: "Алгебра" }];
  const writes = [];
  globalThis.fetch = async (url, options) => {
    if (url === "/api/account") return Response.json({ profile: { id: "teacher", guest: false, displayName: "Анна" }, chats: rows, subjects });
    if (url === "/api/workspace") return Response.json({ courses: [] });
    assert.equal(url, "/api/chats/save");
    assert.equal(options.method, "POST");
    assert.equal(options.headers["X-Account-Id"], "teacher");
    const body = JSON.parse(options.body);
    assert.equal(body.revision, rows[1].revision);
    assert.deepEqual(body.messages, rows[1].messages);
    writes.push([body.id, body.subjectId]);
    rows[1] = { ...body, updatedAt: rows[1].updatedAt, revision: body.revision + 1 };
    return Response.json({ chat: rows[1] });
  };
  async function mount() {
    host = element("root");
    app = renderer.createApp(App);
    app.mount(host);
    await settle();
  }
  const by = (key, value) => find(host, n => value === undefined ? key in n.attrs : n.attrs[key] === value);
  const source = () => by("data-drag-chat", "notes");
  async function openFolder(id) {
    const button = by("data-open-subject", id);
    assert.ok(button);
    button.attrs.onClick({ currentTarget: button });
    await settle();
  }
  async function dropOn(key, id, activeChat) {
    const data = dragData();
    const button = source();
    assert.equal(String(button.attrs.draggable), "true");
    dragEvent(button, "dragstart", data);
    await nextTick();
    assert.equal(data.getData(chatDragType), "notes");
    assert.equal(data.effectAllowed, "move");
    const target = by(key, id);
    assert.ok(target);
    dragEvent(target, "dragenter", data);
    assert.ok(dragEvent(target, "dragover", data).defaultPrevented);
    await nextTick();
    assert.ok(highlighted(target));
    assert.equal(data.dropEffect, "move");
    dragEvent(target, "drop", data);
    await settle();
    assert.ok(!byClass(host, "drag-destinations"));
    assert.ok(by("data-active-chat", activeChat));
    assert.equal(by("aria-labelledby", "history-action-heading"), undefined);
  }

  await mount();
  await dropOn("data-drop-subject", "db", "stay");
  assert.equal(source(), undefined);
  await openFolder("db");
  const openNotes = by("title", "notes");
  openNotes.attrs.onClick({ currentTarget: openNotes });
  await settle();
  await dropOn("data-drop-subject", "math", "notes");
  assert.equal(window.location.searchParams.get("subject"), "math");
  assert.ok(by("data-new-subject-chat", "math"));
  assert.deepEqual(writes, [["notes", "db"], ["notes", "math"]]);
  app.unmount();
  await mount();
  assert.ok(by("data-new-subject-chat", "math"));
  await dropOn("data-drop-history", undefined, "notes");
  assert.equal(window.location.searchParams.has("subject"), false);
  assert.ok(source());
  assert.equal(by("data-leave-subject"), undefined);
  assert.deepEqual(writes, [["notes", "db"], ["notes", "math"], ["notes", null]]);
  const actions = by("data-chat-actions", "notes");
  await actions.attrs.onClick({ currentTarget: actions });
  assert.ok(by("data-move-chat", "notes"), "Перемещение через меню остаётся доступным с клавиатуры");
});

test("отмена переноса снимает подсветку, сброс внешних данных и сброс в ту же папку не перемещают чат", async t => {
  const Sidebar = await sidebarApp("src/components/ChatSidebar.vue");
  const chat = { id: "a", title: "Общий чат", subjectId: null, updatedAt: "2026-12-02" };
  const moves = [], host = element("root");
  const app = renderer.createApp(Sidebar, { chats: [chat], subjects: [{ id: "db", name: "БД" }],
    onDropChat: (...args) => moves.push(args) });
  app.mount(host);
  t.after(() => app.unmount());
  const by = key => find(host, n => key in n.attrs);
  const source = by("data-drag-chat");
  const movesFor = async data => {
    dragEvent(source, "dragstart", data);
    await nextTick();
    const target = by("data-drop-subject");
    assert.ok(target);
    assert.equal(by("data-drop-history"), undefined, "Общую историю нельзя выбрать для уже общего чата");
    return target;
  };
  assert.equal(byClass(host, "drag-destinations"), undefined);
  const externalTarget = by("data-drop-subject");
  for (const external of [dragData([["text/plain", chat.id]]), dragData([[chatDragType, chat.id]])]) {
    assert.equal(dragEvent(externalTarget, "dragover", external).defaultPrevented, false);
    dragEvent(externalTarget, "drop", external);
  }

  for (const cancel of ["dragleave", "dragend", "Escape"]) {
    const data = dragData();
    const target = await movesFor(data);
    assert.equal(dragEvent(target, "dragover", dragData([["text/plain", chat.id]])).defaultPrevented, false);
    dragEvent(target, "dragenter", data);
    dragEvent(target, "dragover", data);
    await nextTick();
    assert.ok(highlighted(target));
    if (cancel === "dragleave") dragEvent(target, "dragleave", data, null);
    else if (cancel === "dragend") dragEvent(source, "dragend", data);
    else find(host, n => n.tag === "aside").attrs.onKeydown({ key: "Escape", preventDefault() {}, stopPropagation() {} });
    await nextTick();
    if (cancel === "dragleave") assert.equal(highlighted(target), false);
    else {
      assert.equal(byClass(host, "drag-destinations"), undefined);
      dragEvent(target, "drop", data);
    }
    dragEvent(source, "dragend", data);
    await nextTick();
  }
  const mismatched = dragData();
  const target = await movesFor(mismatched);
  mismatched.setData(chatDragType, "different");
  dragEvent(target, "drop", mismatched);
  await nextTick();
  assert.deepEqual(moves, []);
});

test("корзина запрашивает удаление выбранной строки, не открывая её", async t => {
  const Sidebar = await sidebarApp("src/components/ChatSidebar.vue");
  const previousDocument = globalThis.document;
  globalThis.document = { activeElement: null };
  t.after(() => { if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument; });
  const chats = ["Первый", "Второй"].map((title, i) => ({ id: String(i), title, updatedAt: "2026-12-02T08:00:00Z" }));
  const collapsed = ref(false);
  const events = [];
  const host = element("root");
  const app = renderer.createApp({ render: () => h(Sidebar, {
    chats, activeId: "0", collapsed: collapsed.value,
    onDeleteChat: id => events.push(["delete-chat", id]), onOpenChat: id => events.push(["open-chat", id]),
  }) });
  app.mount(host);
  const remove = () => find(host, n => n.attrs["data-delete-chat"] === "1");
  const trigger = () => find(host, n => n.attrs["data-chat-actions"] === "1");
  const open = find(host, n => n.attrs.title === "Второй");
  assert.equal(remove(), undefined);
  await trigger().attrs.onClick({ currentTarget: trigger() });
  assert.equal(remove().tag, "button");
  assert.equal(remove().closest("li"), open.closest("li"));
  assert.equal(trigger().attrs["aria-label"], "Действия с чатом «Второй»");
  remove().attrs.onClick();
  assert.deepEqual(events, [["delete-chat", "1"]]);
  assert.equal(find(host, n => n.attrs["aria-current"] === "page").attrs.title, "Первый");
  collapsed.value = true;
  await nextTick();
  assert.equal(remove(), undefined);
  collapsed.value = false;
  await nextTick();
  assert.ok(trigger());
  assert.equal(remove(), undefined);
  app.unmount();
});

test("переименование сохраняет активный чат, Esc возвращает фокус и сворачивание скрывает действия", async t => {
  const Sidebar = await sidebarApp("src/components/ChatSidebar.vue");
  const previousDocument = globalThis.document;
  globalThis.document = { activeElement: null };
  const collapsed = ref(false), subjects = ref([{ id: "math", name: "Алгебра" }]);
  const chats = ["a", "b"].map(id => ({ id, title: id, updatedAt: "2026-11-27" }));
  const events = [];
  const host = element("root");
  const app = renderer.createApp({ render: () => h(Sidebar, {
    subjects: subjects.value, chats, activeId: "a", collapsed: collapsed.value,
    onRenameSubject: id => events.push(["subject", id]), onRenameChat: id => events.push(["chat", id]),
    onOpenChat: id => events.push(["open", id]),
  }) });
  app.mount(host);
  t.after(() => { app.unmount(); if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument; });
  const by = (key, value) => find(host, n => value === undefined ? key in n.attrs : n.attrs[key] === value);
  const click = async node => { node.focus(); await node.attrs.onClick({ currentTarget: node }); await nextTick(); };
  const pencil = by("data-rename-subject", "math");
  await click(pencil);
  assert.equal(document.activeElement, pencil);
  assert.equal(by("data-leave-subject"), undefined);
  const trigger = by("data-chat-actions", "b");
  await click(trigger);
  assert.equal(String(trigger.attrs["aria-expanded"]), "true");
  assert.ok(by("data-chat-action-list").scrolledIntoView);
  assert.equal(document.activeElement, by("data-rename-chat", "b"));
  assert.ok(by("data-move-chat", "b"));
  const escape = { key: "Escape", stopPropagation() { this.stopped = true; }, preventDefault() { this.prevented = true; } };
  trigger.closest("li").attrs.onKeydown(escape);
  await nextTick();
  assert.ok(escape.stopped && escape.prevented);
  assert.equal(document.activeElement, trigger);
  assert.equal(by("data-chat-action-list"), undefined);
  await click(trigger);
  const row = trigger.closest("li");
  row.attrs.onFocusout({ currentTarget: row, relatedTarget: by("data-delete-chat", "b") });
  await nextTick();
  assert.ok(by("data-chat-action-list"));
  row.attrs.onFocusout({ currentTarget: row, relatedTarget: by("data-chat-actions", "a") });
  await nextTick();
  assert.equal(by("data-chat-action-list"), undefined);
  subjects.value = [];
  await click(trigger);
  assert.equal(by("data-move-chat"), undefined);
  await click(by("data-rename-chat", "b"));
  assert.deepEqual(events, [["subject", "math"], ["chat", "b"]]);
  assert.equal(document.activeElement, trigger);
  assert.equal(by("aria-current", "page").attrs.title, "a");
  await click(trigger);
  await click(by("data-chat-actions", "a"));
  assert.equal(by("data-rename-chat", "b"), undefined);
  assert.ok(by("data-rename-chat", "a"));
  collapsed.value = true;
  await nextTick();
  assert.equal(by("data-chat-actions"), undefined);
  assert.equal(by("data-chat-action-list"), undefined);
  assert.equal(by("data-rename-subject"), undefined);
});

test("список предметов, поиск чатов и возврат переключают контекст панели", async t => {
  const Sidebar = await sidebarApp("src/components/ChatSidebar.vue");
  const subjects = ["math", "art", "db", "chem"].map((id, i) => ({ id, name: ["Математика", "История искусства", "Базы данных", "Химия"][i] }));
  const activeSubjectId = ref(null), activeId = ref("general"), collapsed = ref(false);
  const chats = [
    { id: "general", title: "Общий разговор", updatedAt: "2026-11-27" },
    { id: "vectors", title: "Векторы", subjectId: "math", updatedAt: "2026-11-26" },
    { id: "organic", title: "Векторы", subjectId: "chem", updatedAt: "2026-11-25" },
  ];
  const events = [], host = element("root"), previousDocument = globalThis.document;
  globalThis.document = { activeElement: null };
  const app = renderer.createApp({ render: () => h(Sidebar, {
    subjects, chats, activeId: activeId.value, activeSubjectId: activeSubjectId.value,
    collapsed: collapsed.value, showMaterials: true, showHomework: true,
    onOpenSubject: id => { activeSubjectId.value = id; activeId.value = ""; },
    onLeaveSubject: () => { activeSubjectId.value = null; activeId.value = "general"; },
    onOpenChat: id => { activeId.value = id; activeSubjectId.value = chats.find(item => item.id === id).subjectId; },
    onCreateSubject: () => events.push(["create"]), onNewChat: (...args) => events.push(["new", ...args]),
    onOpenMaterials: () => events.push(["materials"]), onOpenHomework: () => events.push(["homework"]),
    onToggle: () => { collapsed.value = !collapsed.value; },
  }) });
  app.mount(host);
  t.after(() => { app.unmount(); if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument; });
  const by = (name, value) => find(host, n => value === undefined ? name in n.attrs : n.attrs[name] === value);
  const click = async node => { assert.ok(node?.attrs.onClick, "Кнопка доступна"); node.focus(); node.attrs.onClick({ target: node, currentTarget: node }); await settle(); };
  const filter = async value => {
    by("id", "sidebar-navigation-query").attrs.onInput({ target: { value } });
    await settle();
  };
  assert.ok(by("data-drag-chat", "general"));
  for (const id of ["math", "art", "db"]) assert.ok(by("data-open-subject", id));
  assert.equal(by("data-open-subject", "chem"), undefined);
  assert.equal(by("aria-label", "Материалы курса"), undefined);
  assert.equal(by("aria-label", "Задания и объявления"), undefined);
  await click(by("data-create-subject"));
  await click(by("aria-label", "Новый чат"));
  await click(by("data-all-subjects"));
  await filter("хим");
  assert.equal(by("data-navigation-result", "math"), undefined);
  await click(by("data-navigation-result", "chem"));
  assert.equal(activeSubjectId.value, "chem");
  assert.ok(by("data-drag-chat", "organic"));
  const footer = byClass(host, "sidebar-footer");
  for (const id of ["general", "vectors"]) assert.equal(by("data-drag-chat", id), undefined);
  assert.equal(by("data-open-subject", "math"), undefined);
  await click(by("data-new-subject-chat", "chem"));
  await click(by("aria-label", "Материалы курса"));
  await click(by("aria-label", "Задания и объявления"));
  assert.deepEqual(events, [["create"], ["new"], ["new", "chem"], ["materials"], ["homework"]]);
  await click(by("data-leave-subject"));
  assert.ok(by("data-drag-chat", "general"));
  assert.equal(footer, byClass(host, "sidebar-footer"));
  await click(by("data-search-chats"));
  await filter("вектор");
  assert.ok(by("data-navigation-result", "organic"));
  await click(by("data-navigation-result", "vectors"));
  assert.equal(activeSubjectId.value, "math");
  assert.equal(by("aria-current", "page").attrs.title, "Векторы");
  await click(by("data-sidebar-toggle"));
  assert.ok(by("id", "sidebar-history").attrs.inert);
  await click(by("data-subjects-shortcut"));
  await filter("искусства");
  await click(by("data-navigation-result", "art"));
  assert.equal(activeSubjectId.value, "art");
});

test("в обоих режимах панель прокручивает только чаты, а календарь и управление остаются вне списка", async t => {
  const Sidebar = await sidebarApp("src/components/ChatSidebar.vue");
  const subjects = [{ id: "db", name: "Базы данных" }, { id: "math", name: "Математика" }];
  const chats = [null, "db", "math"].flatMap(subjectId => Array.from({ length: 16 }, (_, i) => ({
    id: (subjectId || "general") + "-" + i, title: "Занятие " + i, subjectId, updatedAt: "2026-12-02",
  })));
  const context = ref(null), host = element("root");
  const app = renderer.createApp({ render: () => h(Sidebar, {
    chats, subjects, activeSubjectId: context.value, showMaterials: true, showHomework: true,
  }) });
  app.mount(host);
  t.after(() => app.unmount());
  const by = (key, value) => find(host, node => value === undefined ? key in node.attrs : node.attrs[key] === value);
  for (const id of [null, "db", "math"]) {
    context.value = id;
    await nextTick();
    const area = byClass(host, "general-chat-list");
    assert.ok(area);
    for (const chat of chats) {
      const row = by("data-chat-actions", chat.id);
      if (chat.subjectId === id) assert.ok(area.contains(row));
      else assert.equal(row, undefined);
    }
    const actions = [by("data-open-calendar"), by("aria-label", "Личный кабинет"), by("data-sidebar-toggle"),
      ...(id ? [by("data-new-subject-chat", id), by("data-leave-subject"), by("aria-label", "Материалы курса"), by("aria-label", "Задания и объявления")]
        : [by("data-create-subject"), by("data-open-subject", "math"), by("data-all-subjects"), by("data-search-chats"), by("aria-label", "Новый чат")])];
    for (const action of actions) { assert.ok(action); assert.equal(area.contains(action), false); }
  }
});

test("мини-календарь показывает время и длительность занятий, а в свёрнутой панели остаётся кнопкой", async t => {
  const Sidebar = await sidebarApp("src/components/ChatSidebar.vue");
  const collapsed = ref(false);
  const today = ref("");
  const now = ref("");
  const events = [];
  const lessons = ref(JSON.parse(readFileSync(new URL("../../demo/schedule.json", import.meta.url))));
  const previousDocument = globalThis.document;
  globalThis.document = { activeElement: null };
  const host = element("root");
  const app = renderer.createApp({ render: () => h(Sidebar, {
    chats: [], calendarToday: today.value, calendarNow: now.value, calendarLessons: lessons.value, collapsed: collapsed.value,
    onOpenCalendar: (...args) => events.push(args),
  }) });
  app.mount(host);
  t.after(() => { app.unmount(); if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument; });
  const button = find(host, n => "data-open-calendar" in n.attrs);
  const account = find(host, n => n.attrs["aria-label"] === "Личный кабинет");
  assert.equal(button.tag, "button");
  assert.equal(button.attrs["aria-label"], "Календарь");
  assert.equal(button.attrs["aria-haspopup"], "dialog");
  assert.equal(button.parent, account.parent);
  assert.ok(button.parent.children.indexOf(button) < button.parent.children.indexOf(account));
  const grid = () => find(button, n => "data-mini-calendar" in n.attrs);
  const icon = () => find(button, n => n.attrs.href === "#i-calendar");
  const clock = () => find(button, n => "data-mini-clock" in n.attrs);
  const nowLabel = () => find(button, n => "data-mini-now-label" in n.attrs);
  const collect = (node, predicate) => predicate(node) ? [node] : node.children.flatMap(child => collect(child, predicate));
  const datesShown = () => collect(grid(), n => n.tag === "time" && /^\d{4}-\d{2}-\d{2}$/.test(n.attrs.datetime));
  function time(minutes) {
    const value = Math.round(minutes);
    return String(Math.floor(value / 60)).padStart(2, "0") + ":" + String(value % 60).padStart(2, "0");
  }
  function intervals(firstHour, lastHour) {
    const ticks = collect(grid(), n => "data-mini-hour" in n.attrs);
    const expectedHours = Array.from({ length: (lastHour - firstHour) / 2 + 1 }, (_, i) => firstHour + i * 2);
    assert.deepEqual(ticks.map(n => Number(n.attrs["data-mini-hour"])), expectedHours);
    assert.deepEqual(ticks.map(n => n.text), expectedHours.map(hour => time(hour * 60)));
    const tracks = collect(grid(), n => "data-mini-day" in n.attrs);
    assert.deepEqual(tracks.map(n => n.attrs["data-mini-day"]), datesShown().map(n => n.attrs.datetime));
    return tracks.map(track => collect(track, n => "data-mini-slot" in n.attrs).map(slot => {
      const { top, height } = slot.attrs.style;
      assert.match(top, /^[\d.]+%$/);
      assert.match(height, /^[\d.]+%$/);
      const minutesPerPercent = (lastHour - firstHour) * 60 / 100;
      const from = firstHour * 60 + parseFloat(top) * minutesPerPercent;
      return time(from) + "–" + time(from + parseFloat(height) * minutesPerPercent);
    }));
  }
  function checkNow(minutesAfterStart, column) {
    const markers = collect(grid(), n => "data-mini-now" in n.attrs);
    assert.equal(markers.length, 1);
    assert.ok(collect(grid(), n => "data-mini-day" in n.attrs).every(track => !track.contains(markers[0])),
      "Линия текущего времени должна проходить через неделю целиком");
    assert.equal(Math.round(parseFloat(markers[0].attrs.style.top) / 100 * 360), minutesAfterStart);
    const todayLines = collect(markers[0], n => "data-mini-today-line" in n.attrs);
    assert.equal(todayLines.length, 1);
    assert.equal(todayLines[0].attrs["data-day"], today.value);
    assert.equal(Number(todayLines[0].attrs.style.gridColumn), column);
    assert.equal(datesShown()[column - 1].attrs.datetime, today.value);
  }
  assert.equal(grid(), undefined);
  today.value = "2026-12-02";
  await nextTick();
  assert.ok(icon());
  assert.equal(clock(), undefined);
  assert.equal(nowLabel(), undefined);
  now.value = "2026-12-01T23:00:00Z"; // 08:00 on 2 December in Yakutsk
  await nextTick();
  assert.ok(clock(), "В шапке мини-календаря есть часы");
  assert.equal(renderedText(clock()), "Сейчас 08:00");
  assert.ok(icon() && !grid().contains(icon()) && !grid().contains(clock()),
    "Значок и часы остаются доступны, когда сетка скрыта в низком окне");
  assert.equal(renderedText(nowLabel()), "08:00");
  assert.doesNotMatch(renderedText(button), /Календарь|Время/iu);
  assert.deepEqual(intervals(7, 13), [[], [], ["09:00–10:30", "11:00–12:30"], [], [], [], []]);
  const demoSlots = collect(grid(), n => "data-mini-slot" in n.attrs);
  assert.match(demoSlots[0].attrs.title, /Базы данных/);
  assert.match(demoSlots[0].attrs.title, /09:00–10:30/);
  assert.match(demoSlots[1].attrs.title, /Анализ данных/);
  assert.match(demoSlots[1].attrs.title, /11:00–12:30/);
  checkNow(60, 3);
  assert.match(button.attrs["aria-description"], /09:00–10:30/);
  lessons.value = [
    { start: "2026-12-30T14:45:00Z", end: "2026-12-30T15:45:00Z" },
    { start: "2026-12-30T05:15:00+09:00", end: "2026-12-30T07:45:00+09:00" },
    { start: "2027-01-01T17:45:00+09:00", end: "2027-01-01T19:30:00+09:00" },
    { start: "2027-01-01T22:30:00+09:00", end: "2027-01-02T00:00:00+09:00" },
  ];
  today.value = "2026-12-31";
  now.value = "2026-12-30T15:45:00Z";
  await nextTick();
  const dates = datesShown();
  assert.deepEqual(dates.map(n => n.attrs.datetime), [
    "2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31", "2027-01-01", "2027-01-02", "2027-01-03",
  ]);
  assert.deepEqual(dates.map(n => n.parent.children[0].text), ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]);
  assert.deepEqual(dates.filter(n => n.attrs.class === "today").map(n => n.attrs.datetime), [today.value]);
  assert.deepEqual(intervals(0, 6), [[], [], ["05:15–06:00"], ["00:00–00:45"], [], [], []]);
  checkNow(45, 4);
  assert.match(button.attrs["aria-description"], /00:00–00:45/);
  now.value = "2026-12-31T14:30:00Z";
  await nextTick();
  assert.deepEqual(intervals(18, 24), [[], [], ["23:45–24:00"], [], ["18:00–19:30", "22:30–24:00"], [], []]);
  checkNow(330, 4);
  assert.equal(renderedText(nowLabel()), "23:30");
  button.attrs.onClick({ currentTarget: button });
  assert.equal(document.activeElement, button);
  lessons.value = [];
  await nextTick();
  assert.deepEqual(intervals(18, 24), Array.from({ length: 7 }, () => []));
  today.value = "2027-01-03"; // Sunday, just before the end of the week
  now.value = "2027-01-03T14:59:00Z";
  await nextTick();
  checkNow(359, 7);
  today.value = "2027-01-04";
  await nextTick();
  assert.ok(icon());
  assert.equal(clock(), undefined);
  assert.equal(find(grid(), n => "data-mini-now" in n.attrs || "data-mini-today-line" in n.attrs), undefined);
  now.value = "2027-01-03T15:00:00Z"; // Monday, 00:00 in Yakutsk
  await nextTick();
  checkNow(0, 1);
  assert.equal(renderedText(clock()), "Сейчас 00:00");
  collapsed.value = true;
  await nextTick();
  assert.equal(find(host, n => "data-open-calendar" in n.attrs), button);
  assert.equal(grid(), undefined);
  assert.equal(clock(), undefined);
  assert.equal(nowLabel(), undefined);
  assert.ok(icon());
  assert.equal(renderedText(button).trim(), "");
  assert.equal(button.attrs.title, "Календарь");
  button.attrs.onClick({ currentTarget: button });
  assert.deepEqual(events, [[], []]);
});

test("панель помнит свёрнутое состояние и выбранный чат, на телефоне открывается как диалог", async () => {
  const App = await sidebarApp();
  let mobile = false;
  globalThis.window = browserWindow(query => mobile && query.includes("max-width"));
  globalThis.localStorage = storage();
  globalThis.sessionStorage = storage();
  const chats = ["first", "second"].map(id => ({ id, title: id, revision: 1, updatedAt: "2026-12-02T08:00:00Z",
    modelId: "demo", messages: [{ role: "user", text: id }] }));
  const routes = { "/api/account": { profile: { id: "teacher", displayName: "Анна", guest: false }, chats },
    "/api/workspace": { day: "2026-12-02", now: "2026-12-02T01:30:00Z", courses: [
      { id: "db", name: "Базы данных", group: "ИС-21" }, { id: "analytics", name: "Анализ данных", group: "ПИ-22" },
    ] },
    "/api/calendar?start=2026-11-30&days=7": { lessons: JSON.parse(readFileSync(new URL("../../demo/schedule.json", import.meta.url))) },
    "/api/calendar?start=2026-12-07&days=7": { lessons: [{ course_id: "analytics", course: "Анализ данных", group: "ПИ-22",
      start: "2026-12-09T11:00:00+09:00", end: "2026-12-09T12:30:00+09:00", room: "Б-204", topic: "Отчёт", kind: "практика" }] } };
  globalThis.fetch = async url => { assert.ok(routes[url], url); return Response.json(routes[url]); };

  let tree, app;
  globalThis.document = { activeElement: null, querySelector: s => find(tree, n =>
    s === "#chat-sidebar" ? n.attrs.id === "chat-sidebar" : s.includes("h1") ? n.tag === "h1" : n.attrs.id === "account-heading") };
  async function mount() { tree = element("root"); app = renderer.createApp(App); app.mount(tree); await settle(); }
  const attr = (key, value) => find(tree, n => value === undefined ? key in n.attrs : n.attrs[key] === value);
  const toggle = () => attr("data-sidebar-toggle");
  const click = async node => { assert.ok(node?.attrs.onClick, "кнопка должна иметь обработчик"); node.focus(); node.attrs.onClick({ target: node, currentTarget: node }); await settle(); };
  function checkWorkspaceClock() {
    const marker = attr("data-mini-now");
    assert.ok(marker, "Время из /api/workspace передаётся в мини-календарь");
    assert.ok(attr("data-mini-calendar").contains(marker));
    assert.equal(marker.attrs.style.top, "25%"); // 10:30 within 09:00–15:00 in Yakutsk
  }
  await mount();
  checkWorkspaceClock();
  await click(attr("title", "second"));
  assert.ok(attr("data-active-chat", "second"));
  assert.equal(window.location.searchParams.get("chat"), "second");
  const editor = { open: true, requestClose() { this.confirmed = true; } };
  document.activeElement = { closest: () => editor };
  window.history.go(-1);
  await settle();
  assert.ok(editor.confirmed);
  assert.ok(attr("data-active-chat", "second"));
  assert.equal(window.location.searchParams.get("chat"), "second");
  await click(byClass(tree, "account-link"));
  assert.equal(window.location.searchParams.get("view"), "account");
  window.history.go(-1);
  await settle();
  assert.ok(attr("data-active-chat", "second"));
  assert.equal(document.activeElement, attr("data-active-chat", "second"));
  window.history.go(-1);
  await settle();
  assert.ok(attr("data-active-chat", "first"));
  window.history.go(1);
  await settle();
  assert.ok(attr("data-active-chat", "second"));
  const historyNav = attr("id", "sidebar-history");
  const historyList = byClass(historyNav, "general-chat-list");
  historyList.scrollTop = 48;
  const originalButton = toggle();
  assert.equal(String(originalButton.attrs["aria-expanded"]), "true");
  await click(originalButton);
  assert.equal(toggle(), originalButton);
  assert.equal(document.activeElement, toggle());
  await click(attr("data-open-calendar"));
  const calendar = () => attr("aria-labelledby", "schedule-calendar-heading");
  assert.ok(calendar().open);
  assert.equal(document.activeElement, attr("data-close-calendar"));
  const heading = () => renderedText(attr("id", "schedule-calendar-heading"));
  assert.match(heading(), /30\s+ноя.*6\s+дек.*2026/iu);
  assert.doesNotMatch(renderedText(calendar()), /Календарь|Время/iu);
  assert.equal(find(calendar(), n => n.tag === "button" && ["День", "Неделя"].includes(renderedText(n).trim())), undefined);
  const marker = () => find(calendar(), n => "data-calendar-now" in n.attrs);
  assert.ok(marker());
  assert.ok(find(marker(), n => "data-calendar-today-line" in n.attrs && n.attrs["data-day"] === "2026-12-02"));
  assert.equal(find(calendar(), n => String(n.attrs.class || "").split(/\s+/).includes("day-track") && n.contains(marker())), undefined);
  const groupCheck = group => find(calendar(), n => n.tag === "input" && n.attrs.type === "checkbox" && n.attrs.value === group);
  assert.equal(groupCheck("ИС-21").attrs.checked, true);
  const analyticsGroup = groupCheck("ПИ-22");
  analyticsGroup.attrs.onChange({ target: { checked: false } });
  await settle();
  assert.equal(groupCheck("ПИ-22").attrs.checked, false);
  assert.equal(find(calendar(), n => n.tag === "button" && n.attrs["aria-label"]?.includes("Анализ данных")), undefined);
  const lesson = find(calendar(), n => n.tag === "button" && n.attrs["aria-label"]?.includes("А-305"));
  assert.equal(lesson.attrs.type, "button");
  assert.notEqual(Number(lesson.attrs.tabindex), -1);
  assert.ok(!lesson.attrs.disabled);
  await click(lesson);
  assert.match(attr("id", "calendar-lesson").text, /09:00–10:30.*Базы данных.*ИС-21.*SQL JOIN.*А-305/);
  await click(attr("aria-label", "Следующая неделя"));
  assert.match(heading(), /7\s*[–—-]\s*13\s+дек.*2026/iu);
  assert.equal(marker(), undefined);
  assert.equal(attr("id", "calendar-lesson"), undefined);
  assert.ok(find(calendar(), n => n.attrs.role === "status" && renderedText(n).includes("Нет занятий для выбранных групп.")));
  assert.equal(groupCheck("ИС-21").attrs.checked, true);
  assert.equal(groupCheck("ПИ-22").attrs.checked, false);
  await click(attr("aria-label", "Предыдущая неделя"));
  assert.match(heading(), /30\s+ноя.*6\s+дек.*2026/iu);
  assert.ok(marker());
  await click(attr("data-close-calendar"));
  assert.equal(calendar(), undefined);
  assert.equal(document.activeElement, attr("data-open-calendar"));
  assert.ok(attr("data-active-chat", "second"));
  assert.equal(String(toggle().attrs["aria-expanded"]), "false");
  assert.equal(localStorage.getItem("teaching-assistant.sidebar.v1"), "closed");
  assert.ok(attr("aria-label", "Новый чат"));
  assert.ok(find(tree, n => n.tag === "button" && n.attrs["aria-label"]?.startsWith("Личный кабинет")));
  assert.ok(attr("data-active-chat", "second"));
  assert.equal(attr("id", "sidebar-history"), historyNav);
  assert.ok(historyNav.style.display === "none" || (historyNav.attrs.inert && String(historyNav.attrs["aria-hidden"]) === "true"));
  assert.equal(attr("aria-label", "Открыть историю чатов и личный кабинет"), undefined);
  await click(toggle());
  assert.equal(byClass(historyNav, "general-chat-list"), historyList);
  assert.equal(historyList.scrollTop, 48);
  await click(toggle());

  app.unmount();
  await mount();
  assert.equal(String(toggle().attrs["aria-expanded"]), "false");
  assert.ok(attr("data-active-chat", "second"));
  await click(toggle());
  assert.equal(document.activeElement, toggle());
  assert.equal(String(toggle().attrs["aria-expanded"]), "true");
  assert.equal(localStorage.getItem("teaching-assistant.sidebar.v1"), "open");
  assert.equal(attr("aria-current", "page").attrs.title, "second");
  assert.ok(attr("data-active-chat", "second"));
  await click(toggle());
  await click(find(tree, n => n.attrs["aria-label"]?.startsWith("Личный кабинет")));
  assert.ok(attr("id", "account-heading"));
  await click(attr("aria-label", "Новый чат"));
  assert.notEqual(attr("data-active-chat").attrs["data-active-chat"], "second");
  app.unmount();

  mobile = true;
  await mount();
  const opener = find(tree, n => n.tag === "button" && n.attrs["aria-controls"] === "chat-sidebar");
  const drawer = find(tree, n => n.tag === "dialog");
  assert.ok(drawer);
  await click(opener);
  checkWorkspaceClock();
  assert.ok(drawer.open);
  assert.equal(String(opener.attrs["aria-expanded"]), "true");
  assert.equal(toggle().attrs["aria-label"], "Закрыть боковую панель");
  assert.equal(document.activeElement, toggle());
  await click(attr("data-open-calendar"));
  assert.ok(calendar().open && drawer.open);
  calendar().attrs.onCancel({ preventDefault() {} });
  await settle();
  assert.equal(calendar(), undefined);
  assert.ok(drawer.open);
  assert.equal(document.activeElement, attr("data-open-calendar"));
  await click(toggle());
  assert.equal(drawer.open, false);
  assert.equal(String(opener.attrs["aria-expanded"]), "false");
  assert.equal(document.activeElement, opener);
  app.unmount();
});

test("создание, перенос на другую неделю и удаление занятия обновляют оба календаря текущего профиля", async t => {
  const App = await sidebarApp("src/App.vue", {
    CalendarEventEditor: `<script setup>
      const props = defineProps(["lesson", "save", "remove", "day", "startMinute", "courses", "groups"]);
      const emit = defineEmits(["saved", "close"]);
      async function save(fields) { await props.save(fields); emit("saved", fields.start.slice(0, 10)); }
      async function remove() { await props.remove(); emit("saved", props.day); }
      </script><template><div><button data-editor-save @click="save($event.detail)">Сохранить</button>
      <button v-if="lesson" data-editor-delete @click="remove">Удалить</button></div></template>`,
  });
  const prior = { window: globalThis.window, document: globalThis.document, localStorage: globalThis.localStorage, sessionStorage: globalThis.sessionStorage };
  globalThis.window = browserWindow();
  globalThis.document = { querySelector: () => null };
  globalThis.localStorage = storage();
  globalThis.sessionStorage = storage();
  const today = "2026-12-02", nextDate = "2026-12-09", owner = "test-teacher";
  const writes = [];
  let lesson;
  t.mock.method(globalThis, "fetch", async (url, options = {}) => {
    if (url === "/api/account") return Response.json({ profile: { id: owner, displayName: "Тест", guest: false }, chats: [] });
    if (url === "/api/workspace") return Response.json({ day: today, now: today + "T09:00:00+09:00",
      courses: [{ id: "math", name: "Математика", group: "Т-01" }] });
    if (url.startsWith("/api/calendar?")) {
      const period = new URL(url, "http://localhost").searchParams.get("start");
      const lessonWeek = lesson?.start.startsWith(nextDate) ? "2026-12-07" : "2026-11-30";
      return Response.json({ lessons: lesson && lessonWeek === period ? [lesson] : [] });
    }
    const body = JSON.parse(options.body);
    writes.push({ url, method: options.method, owner: options.headers["X-Account-Id"], body });
    lesson = url === "/api/calendar/save" ? { ...body, revision: body.revision + 1 } : undefined;
    return Response.json({ ok: true });
  });
  const tree = element("root"), app = renderer.createApp(App);
  t.after(() => {
    app.unmount();
    for (const [key, value] of Object.entries(prior)) {
      if (value === undefined) delete globalThis[key]; else globalThis[key] = value;
    }
  });
  app.mount(tree);
  const by = attr => find(tree, node => attr in node.attrs);
  async function click(node, detail) {
    assert.ok(node?.attrs.onClick);
    await node.attrs.onClick({ currentTarget: node, target: node, detail });
    await settle();
  }
  const fields = date => ({ course: "Математика", group: "Т-01", room: "101", topic: "", kind: "лекция",
    start: date + "T09:00:00+09:00", end: date + "T10:30:00+09:00" });
  await settle();
  await click(by("data-open-calendar"));
  await click(by("data-create-lesson"));
  await click(by("data-editor-save"), fields(today));
  const id = writes[0].body.id;
  assert.match(id, /^personal:[\da-f-]{36}$/);
  assert.equal(by("data-mini-slot").attrs["data-mini-slot"], id);
  await click(byClass(tree, "lesson"));
  await click(by("data-editor-save"), fields(nextDate));
  assert.equal(by("data-mini-slot"), undefined);
  const moved = byClass(tree, "lesson");
  assert.match(moved.attrs["aria-label"], /9 декабря.*Математика/);
  await click(moved);
  await click(by("data-editor-delete"));
  assert.equal(byClass(tree, "lesson"), undefined);
  assert.equal(by("data-mini-slot"), undefined);
  assert.deepEqual(writes, [
    { url: "/api/calendar/save", method: "POST", owner, body: { ...fields(today), id, revision: 0 } },
    { url: "/api/calendar/save", method: "POST", owner, body: { ...fields(nextDate), id, revision: 1 } },
    { url: "/api/calendar/delete", method: "POST", owner, body: { id, revision: 2 } },
  ]);
});


test("преподаватель открывает материалы из левой панели и загружает файл в выбранный курс", async t => {
  const App = await sidebarApp();
  const host = element("root");
  globalThis.window = browserWindow(() => false);
  globalThis.sessionStorage = storage();
  globalThis.localStorage = storage();
  const by = (key, value) => find(host, node => node.attrs[key] === value);
  globalThis.document = { activeElement: null, querySelector: selector => by("id", selector.slice(1)) };
  const courseList = [{ id: "db", name: "Базы данных" }, { id: "analytics", name: "Анализ данных" }];
  const uploads = [];
  const edits = [];
  globalThis.fetch = async (url, options) => {
    if (url === "/api/account") return Response.json({ profile: { id: "teacher", guest: false }, chats: [], subjects: [] });
    if (url === "/api/workspace") return Response.json({ courses: courseList, mode: "demo" });
    if (url.startsWith("/api/calendar?")) return Response.json({ lessons: [] });
    if (url === "/api/models") return Response.json({ models: [] });
    const data = JSON.parse(options.body);
    assert.equal(options.headers["X-Account-Id"], "teacher");
    if (url === "/api/course-materials/list") return Response.json({
      courses: courseList, materials: [{ id: "db/base", courseId: "db", document: "Практикум", section: "Практика 4" }],
    });
    if (url === "/api/course-materials/upload") {
      uploads.push(data);
      return Response.json({ material: {
        id: "upload/file", courseId: data.courseId, document: data.filename, section: null, version: 1, text: "# Новый учебный материал\n\n**Критерии**",
      } });
    }
    if (url === "/api/course-materials/edit") {
      edits.push(data);
      return Response.json({ material: {
        id: data.id, courseId: "analytics", document: "Лекция.md", section: null, version: 2, text: data.text,
      } });
    }
    throw new Error("Неожиданный запрос " + url);
  };
  const app = renderer.createApp(App);
  app.mount(host);
  t.after(() => app.unmount());
  await settle();
  const sidebar = by("aria-label", "Боковая панель");
  assert.equal(find(sidebar, node => node.attrs["aria-label"] === "Материалы курса"), undefined);
  const catalog = find(sidebar, node => "data-all-subjects" in node.attrs);
  catalog.attrs.onClick({ currentTarget: catalog });
  await settle();
  const open = find(host, node => node.tag === "button" && renderedText(node) === "Все материалы");
  assert.ok(open);
  open.attrs.onClick();
  await settle();
  assert.equal(window.location.searchParams.get("view"), "materials");
  assert.equal(window.location.searchParams.has("subject"), false);
  assert.ok(renderedText(host).includes("Практикум"));
  const course = by("id", "materials-course");
  course.attrs.onChange({ target: { value: "analytics" } });
  await settle();
  assert.ok(!renderedText(host).includes("Практикум"));
  const input = by("type", "file");
  await input.attrs.onChange({ target: { files: [new File(["new content"], "Лекция.md")], value: "Лекция.md" } });
  await settle();
  assert.deepEqual(uploads, [{ courseId: "analytics", filename: "Лекция.md", content: "bmV3IGNvbnRlbnQ=" }]);
  assert.ok(find(host, node => node.tag === "h2" && renderedText(node) === "Новый учебный материал"));
  assert.ok(find(host, node => node.tag === "strong" && renderedText(node) === "Критерии"));
  const edit = by("aria-label", "Редактировать Markdown");
  assert.ok(edit);
  edit.attrs.onClick();
  await settle();
  const textarea = by("id", "materials-markdown");
  assert.equal(textarea.attrs.value, "# Новый учебный материал\n\n**Критерии**");
  textarea.attrs.onInput({ target: { value: "## Новая версия\n\n- Пункт" } });
  await settle();
  const form = by("aria-label", "Редактор Markdown");
  await form.attrs.onSubmit({ preventDefault() {} });
  await settle();
  assert.deepEqual(edits, [{ id: "upload/file", version: 1, text: "## Новая версия\n\n- Пункт" }]);
  assert.ok(find(host, node => node.tag === "li" && renderedText(node) === "Пункт"));
  assert.equal(by("id", "materials-markdown"), undefined);
});

test("материалы связывают прежний курс с явно выбранным курсом после повторной попытки", async t => {
  const App = await sidebarApp();
  const host = element("root");
  const prior = { window: globalThis.window, document: globalThis.document, localStorage: globalThis.localStorage, sessionStorage: globalThis.sessionStorage };
  globalThis.window = browserWindow();
  globalThis.window.history.replaceState(null, "", "https://teacher.example/?view=materials");
  globalThis.localStorage = storage();
  globalThis.sessionStorage = storage();
  globalThis.document = { activeElement: null, querySelector: () => null };
  const oldId = "retired:physics-archive", subject = { id: crypto.randomUUID(), name: "Физика" };
  const subjectId = "subject:" + subject.id, owner = "test-teacher";
  let linked = false, settingsReads = 0;
  const attempts = [];
  function courses() {
    return [...(linked ? [] : [{ id: oldId, name: "Физика из архива" }]), { id: subjectId, name: subject.name }];
  }
  t.mock.method(globalThis, "fetch", async (url, options = {}) => {
    if (url === "/api/account") return Response.json({ profile: { id: owner, guest: false }, chats: [], subjects: [subject] });
    if (url === "/api/workspace") {
      settingsReads++;
      return Response.json({ courses: courses(), mode: "demo", day: "2026-12-02", now: "2026-12-02T09:00:00+09:00" });
    }
    if (url.startsWith("/api/calendar?")) return Response.json({ lessons: [] });
    if (url === "/api/course-materials/list") return Response.json({
      courses: courses(), materials: [{ id: "upload/file", courseId: linked ? subjectId : oldId, document: "Практикум" }],
    });
    assert.equal(url, "/api/subjects/link-calendar");
    assert.equal(options.headers["X-Account-Id"], owner);
    attempts.push(JSON.parse(options.body));
    if (attempts.length === 1) return Response.json({ error: "Сбой. Повторите попытку." }, { status: 503 });
    linked = true;
    return Response.json({ courseId: subjectId });
  });
  const app = renderer.createApp(App);
  t.after(() => {
    app.unmount();
    for (const [key, value] of Object.entries(prior)) {
      if (value === undefined) delete globalThis[key]; else globalThis[key] = value;
    }
  });
  const byId = id => find(host, node => node.attrs.id === id);
  const button = name => find(host, node => node.tag === "button" && renderedText(node) === name);
  app.mount(host);
  await settle();
  byId("materials-course").attrs.onChange({ target: { value: oldId } });
  await settle();
  await button("Связать с моим курсом").attrs.onClick();
  assert.ok(button("Связать курсы").attrs.disabled);
  byId("materials-link-target").attrs.onChange({ target: { value: subjectId } });
  await settle();
  assert.match(renderedText(host), /курса «Физика из архива · Из прежнего каталога» появятся в курсе «Физика»/);
  const form = find(host, node => node.tag === "form" && node.attrs.class === "material-link-form");
  const event = { preventDefault() {} };
  await form.attrs.onSubmit(event);
  await settle();
  assert.match(renderedText(host), /Сбой\. Повторите попытку\./);
  assert.equal(byId("materials-course").attrs.value, oldId);
  await form.attrs.onSubmit(event);
  await settle();
  assert.deepEqual(attempts, Array(2).fill({ courseId: oldId, subjectId: subject.id }));
  assert.equal(byId("materials-course").attrs.value, subjectId);
  assert.equal(button("Связать с моим курсом"), undefined);
  assert.ok(renderedText(host).includes("Практикум"));
  assert.equal(settingsReads, 2);
});

test("предпросмотр расписания блокирует сохранение, пока не выбран одноимённый курс", async t => {
  const Dialog = await sidebarApp("src/components/CalendarProposalDialog.vue");
  const previous = globalThis.document;
  globalThis.document = { activeElement: null };
  const host = element("root");
  const lesson = { course: "Алгебра", start: "2026-12-02T09:00:00+09:00", end: "2026-12-02T10:00:00+09:00" };
  const courses = [
    { id: "algebra", name: "Алгебра", group: "ИС-21" },
    { id: "subject:algebra", name: "Алгебра", group: "ИС-22" },
  ];
  const writes = [];
  const app = renderer.createApp(Dialog, { changes: [{ action: "create", lesson }], courses,
    profile: { id: "teacher" }, request: () => assert.fail("Открыт готовый предпросмотр"),
    async apply(changes, owner) { writes.push({ owner, changes }); return { applied: 1 }; },
  });
  t.after(() => {
    app.unmount();
    if (previous === undefined) delete globalThis.document; else globalThis.document = previous;
  });
  app.mount(host);
  const event = { preventDefault() {} };
  const form = find(host, node => node.tag === "form");
  const submit = () => find(host, node => node.tag === "button" && node.attrs.type === "submit");
  assert.ok(submit().attrs.disabled);
  await form.attrs.onSubmit(event);
  assert.deepEqual(writes, []);
  const select = find(host, node => node.tag === "select");
  assert.match(renderedText(select), /ИС-21 · Общее расписание.*ИС-22 · Мой курс/);
  select.attrs.onChange({ target: { value: "subject:algebra" } });
  await nextTick();
  assert.ok(!submit().attrs.disabled);
  await form.attrs.onSubmit(event);
  assert.deepEqual(writes, [{ owner: "teacher", changes: [{ action: "create", lesson: { ...lesson, courseId: "subject:algebra" } }] }]);
});

test("новое задание внутри курса предлагает только группы этого курса и не скрывает чужое открытое задание", async t => {
  const Workspace = await sidebarApp("src/components/HomeworkWorkspace.vue");
  const previous = { window: globalThis.window, document: globalThis.document };
  globalThis.window = browserWindow();
  globalThis.document = { activeElement: null };
  t.after(() => {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[key]; else globalThis[key] = value;
    }
  });
  const courses = [
    { id: "subject:physics", name: "Физика", group: "Х-21" },
    { id: "subject:algebra", name: "Алгебра", group: "А-21" },
  ];
  const rendered = async (selected, subject) => {
    const host = element("root");
    const app = renderer.createApp(Workspace, { courses, models: [], selected, subject, async call(action) {
      assert.equal(action, "detail");
      return { assignment: { id: "existing", version: 1, title: "Квадратные уравнения", course: "Алгебра",
        courseId: "subject:algebra", group: "А-20", sourceIds: [], criteria: [] }, sources: [], reviews: [] };
    } });
    app.mount(host);
    try {
      await settle();
      const choice = find(host, node => node.tag === "select");
      return { selected: choice.attrs.value, options: renderedText(choice), text: renderedText(host) };
    } finally { app.unmount(); }
  };
  const scoped = await rendered("new", { id: "physics" });
  assert.equal(scoped.selected, JSON.stringify(["subject:physics", "Х-21"]));
  assert.match(scoped.options, /Физика · Х-21/);
  assert.doesNotMatch(scoped.options, /Алгебра/);
  const noGroups = await rendered("new", { id: "chemistry" });
  assert.equal(noGroups.selected, "");
  assert.doesNotMatch(noGroups.options, /Алгебра|Физика/);
  assert.match(noGroups.text, /Добавьте в календарь занятие с группой для этого курса/);
  const general = await rendered("new");
  assert.match(general.options, /Физика · Х-21/);
  assert.match(general.options, /Алгебра · А-21/);
  const existing = await rendered("existing", { id: "physics" });
  assert.equal(existing.selected, JSON.stringify(["subject:algebra", "А-20"]));
  assert.match(existing.options, /Алгебра · А-20/);
});
