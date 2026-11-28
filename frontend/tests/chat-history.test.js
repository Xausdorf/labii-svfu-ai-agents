import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { useChatHistory } from "../src/chat-history.js";

beforeEach(t => {
  const previous = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  const entries = new Map();
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
    getItem: key => entries.get(key) ?? null,
    setItem: (key, value) => entries.set(key, String(value)),
    removeItem: key => entries.delete(key),
  } });
  t.after(() => {
    if (previous) Object.defineProperty(globalThis, "sessionStorage", previous);
    else delete globalThis.sessionStorage;
  });
});

const user = text => ({ role: "user", text });
const account = (id, chats = [], guest = false) => ({ profile: { id, guest }, chats });
const record = (id, title, revision = 1) => ({
  id, title, revision, messages: [user(title)], modelId: "demo", updatedAt: "2026-12-02T09:00:00Z",
});
const saved = payload => ({ chat: { ...payload, revision: payload.revision + 1, updatedAt: "2026-12-02T11:00:00Z" } });
const history = request => useChatHistory(request, () => "demo");
const subjects = [{ id: "db", name: "Базы данных" }, { id: "math", name: "Математика" }];
const inSubjects = (id, chats = []) => ({ ...account(id, chats), subjects: [...subjects] });
const deleted = ({ id }) => ({ id, deleted: true });
const conflict = chat => Object.assign(new Error("Версия чата изменилась."), { code: "revision_conflict", data: { chat } });
const renameConflict = (code, data) => Object.assign(new Error("Название изменилось."), { code, data });
function deferred() {
  let resolve, reject;
  const promise = new Promise((yes, no) => { resolve = yes; reject = no; });
  return { promise, resolve, reject };
}

test("загружает все чаты профиля и сохраняет поздний ответ в первоначальном чате", async () => {
  const writes = [];
  let finishFirst;
  const h = history((url, payload, owner) => {
    assert.equal(url, "/api/chats/save");
    assert.equal(owner, "alice");
    // Зафиксировать снимок в момент отправки, как при сериализации HTTP-запроса.
    writes.push(JSON.parse(JSON.stringify(payload)));
    if (writes.length === 1) return new Promise(resolve => { finishFirst = () => resolve(saved(writes[0])); });
    return Promise.resolve(saved(payload));
  });
  const rows = [record("one", "Расписание"), record("two", "Материалы"), record("three", "Отзыв")];
  await h.open(account("alice", rows));
  assert.deepEqual(h.recent.value.map(c => c.id).sort(), ["one", "three", "two"]);
  const first = h.active.value;
  first.messages.push(user("А завтра?"));
  h.changed(first);
  h.select("two");
  first.messages.push({ role: "assistant", text: "Занятий нет." });
  h.changed(first);
  const flushed = h.flush();
  assert.equal(writes.length, 1);
  finishFirst();
  assert.equal(await flushed, true);
  assert.deepEqual(writes.map(c => [c.id, c.revision, c.messages.at(-1).text]),
    [["one", 1, "А завтра?"], ["one", 2, "Занятий нет."]]);
  assert.equal(first.revision, 3);
  assert.equal(h.active.value.id, "two");
  assert.deepEqual(h.active.value.messages, rows[1].messages);
});

test("журнал восстанавливает несохранённый чат у владельца после перезагрузки", async () => {
  const offline = history(async () => { throw new Error("Связь прервалась"); });
  await offline.open(account("alice"));
  const original = offline.active.value;
  original.modelId = "local-model";
  original.messages.push(user("Расписание"), { role: "assistant", text: "В 09:00." });
  await offline.changed(original);
  assert.equal(await offline.flush(), false);
  assert.equal(offline.error.value, "Связь прервалась");

  const writes = [];
  const fresh = history(async (_url, payload, owner) => {
    writes.push([owner, payload.id]);
    return saved(payload);
  });
  await fresh.open(account("bob"));
  assert.deepEqual(writes, []);
  await fresh.open(account("alice"));
  assert.deepEqual(writes, [["alice", original.id]]);
  assert.equal(fresh.active.value.modelId, original.modelId);
  assert.equal(fresh.active.value.messages.at(-1).text, "В 09:00.");
  assert.equal(sessionStorage.getItem("teaching-assistant.unsaved.v2.alice"), null);
});

test("при конфликте ревизий сохраняет копию и оставляет доступной серверную версию", async () => {
  const remote = record("one", "Правка с другого устройства", 4);
  const h = history(async (_url, payload) => {
    if (payload.id === remote.id) {
      throw Object.assign(new Error("Конфликт"), { code: "revision_conflict", data: { chat: remote } });
    }
    assert.equal(payload.revision, 0);
    return saved(payload);
  });
  await h.open(account("alice", [record("one", "Начальная версия", 3)]));
  const copy = h.active.value;
  copy.messages.push(user("Моя правка"));
  await h.changed(copy);
  assert.notEqual(copy.id, remote.id);
  assert.equal(copy.revision, 1);
  assert.equal(h.active.value.id, copy.id);
  assert.equal(copy.messages.at(-1).text, "Моя правка");
  h.select(remote.id);
  assert.equal(h.active.value.revision, 4);
  assert.deepEqual(h.active.value.messages, remote.messages);
});

test("смена профиля во время сохранения исключает отправку старого ответа от нового владельца", async () => {
  const owners = [];
  let finish;
  const h = history((_url, payload, owner) => {
    owners.push(owner);
    return new Promise(resolve => { finish = () => resolve(saved(payload)); });
  });
  await h.open(account("alice"));
  const old = h.active.value;
  old.messages.push(user("Вопрос Алисы"));
  const pending = h.changed(old);
  await h.open(account("bob"));
  old.messages.push({ role: "assistant", text: "Ответ Алисе" });
  h.changed(old);
  finish();
  await pending;
  assert.equal(await h.flush(), true);
  assert.deepEqual(owners, ["alice"]);
  assert.deepEqual(h.active.value.messages, []);
});

test("прерванный импорт прежнего sessionStorage продолжается только в исходном гостевом профиле", async () => {
  const key = "kafedra.chat.v1";
  sessionStorage.setItem(key, JSON.stringify([user("Вопрос гостя")]));
  const offline = history(async () => { throw new Error("Нет связи"); });
  await offline.open(account("guest-a", [], true));
  assert.equal(offline.active.value.messages[0].text, "Вопрос гостя");
  assert.notEqual(sessionStorage.getItem(key), null);
  const importId = offline.active.value.id;
  const owners = [];
  const online = history(async (_url, payload, owner) => {
    owners.push(owner);
    return saved(payload);
  });
  await online.open(account("signed-in"));
  await online.open(account("guest-b", [], true));
  assert.deepEqual(owners, []);
  assert.deepEqual(online.active.value.messages, []);
  await online.open(account("guest-a", [], true));
  assert.deepEqual(owners, ["guest-a"]);
  assert.equal(online.active.value.id, importId);
  assert.equal(online.active.value.messages[0].text, "Вопрос гостя");
  assert.equal(sessionStorage.getItem(key), null);
});

test("удаление выбирает следующего, предыдущего соседа или новый чат в том же предмете", async () => {
  const requests = [];
  const h = history(async (url, payload, owner) => {
    requests.push([url, payload, owner]);
    return deleted(payload);
  });
  const rows = ["a", "b", "c"].map(id => ({ ...record(id, id), subjectId: "db" }));
  await h.open(inSubjects("alice", [rows[0], record("other", "Общий"), ...rows.slice(1)]));
  h.select("b");
  await h.remove("b");
  assert.equal(h.active.value.id, "c");
  await h.remove("b");
  await h.remove("c");
  assert.equal(h.active.value.id, "a");
  await h.remove("other");
  assert.equal(h.active.value.id, "a");
  await h.remove("a");
  assert.equal(h.active.value.subjectId, "db");
  assert.deepEqual(h.active.value.messages, []);
  assert.deepEqual(requests, ["b", "c", "other", "a"].map(id => ["/api/chats/delete", { id, revision: 1 }, "alice"]));
});

test("удаление ждёт сохранения, поздний ответ во время удаления и после него не записывается", async () => {
  const storing = deferred(), deleting = deferred(), started = deferred();
  const calls = [];
  const h = history((url, data, owner) => {
    calls.push([url, data.id, data.revision, owner]);
    if (url.endsWith("/save")) return storing.promise;
    started.resolve();
    return deleting.promise;
  });
  await h.open(account("alice", [record("a", "SQL"), record("b", "Второй чат")]));
  const chat = h.active.value;
  chat.messages.push(user("Вопрос"));
  h.changed(chat);
  const removing = h.remove("a");
  const duplicate = h.remove("a");
  h.select("b");
  assert.equal(calls.length, 1);
  storing.resolve(saved(chat));
  await started.promise;
  chat.messages.push({ role: "assistant", text: "Ответ" });
  h.changed(chat);
  const flushing = h.flush();
  deleting.resolve(deleted(chat));
  await Promise.all([removing, duplicate]);
  await h.changed(chat);
  assert.equal(await flushing, true);
  assert.equal(h.active.value.id, "b");
  assert.equal(sessionStorage.getItem("teaching-assistant.unsaved.v2.alice"), null);
  assert.deepEqual(calls, [["/api/chats/save", "a", 1, "alice"], ["/api/chats/delete", "a", 2, "alice"]]);
});

test("конфликт удаления показывает актуальную версию и сохраняет черновик до повторного подтверждения", async () => {
  const revisions = [];
  const h = history(async (_url, body) => {
    revisions.push(body.revision);
    if (revisions.length === 1) throw conflict({ ...record("a", "Новая версия", 3), subjectId: "db" });
    return deleted(body);
  });
  await h.open(inSubjects("alice", [record("a", "Старый текст")]));
  h.active.value.draft = "Набранный вопрос";
  await assert.rejects(h.remove("a"), /подтвердите удаление ещё раз/u);
  assert.equal(h.active.value.messages[0].text, "Новая версия");
  assert.equal(h.active.value.subjectId, "db");
  assert.equal(h.active.value.draft, "Набранный вопрос");
  await h.remove("a");
  assert.deepEqual(revisions, [1, 3]);
  assert.deepEqual(h.recent.value, []);
});

test("при сбое удаления черновик и поздняя реплика остаются, удаление локального черновика отправляет ревизию ноль", async () => {
  const failure = deferred(), writes = [];
  const h = history(async (url, data) => {
    if (url.endsWith("/save")) {
      writes.push(data.messages.at(-1).text);
      return saved(data);
    }
    if (data.id === "a") return failure.promise;
    assert.equal(data.revision, 0);
    return deleted(data);
  });
  await h.open(account("alice", [record("a", "Вопрос")]));
  const chat = h.active.value;
  chat.draft = "Черновик";
  const removing = h.remove(chat.id);
  chat.messages.push({ role: "assistant", text: "Поздний ответ" });
  h.changed(chat);
  failure.reject(new Error("Нет связи."));
  await assert.rejects(removing, /Нет связи/u);
  await h.flush();
  assert.equal(h.active.value.draft, "Черновик");
  assert.deepEqual(writes, ["Поздний ответ"]);
  h.newChat();
  h.active.value.draft = "Только на этом устройстве";
  await h.remove(h.active.value.id);
  assert.equal(h.active.value.id, "a");
});

test("ответ chat_deleted на восстановление журнала убирает запись без новой копии", async () => {
  const key = "teaching-assistant.unsaved.v2.alice";
  sessionStorage.setItem(key, JSON.stringify([record("a", "Ранее сохранённый вопрос", 2)]));
  const attempts = [];
  const h = history(async (_url, data) => {
    attempts.push(data.id);
    throw Object.assign(new Error("Этот чат уже удалён."), { code: "chat_deleted" });
  });
  await h.open(account("alice", [record("b", "Другой чат")]));
  assert.equal(h.active.value.id, "b");
  assert.deepEqual(h.recent.value.map(c => c.id), ["b"]);
  assert.equal(sessionStorage.getItem(key), null);
  await h.flush();
  assert.deepEqual(attempts, ["a"]);
});

test("ожидание сохранения перед удалением и создание предмета не затрагивают новый профиль", async () => {
  const storing = deferred(), creating = deferred(), owners = [];
  const h = history((url, body, owner) => {
    owners.push([url, owner]);
    if (url.endsWith("/create")) return creating.promise;
    assert.equal(url, "/api/chats/save");
    return storing.promise;
  });
  await h.open(inSubjects("alice", [record("a", "Вопрос Алисы")]));
  const chat = h.active.value;
  chat.messages.push(user("Изменения"));
  h.changed(chat);
  const removing = h.remove(chat.id);
  const adding = h.createSubject("Новый предмет");
  await h.open(account("bob", [record("b", "Вопрос Бориса")]));
  storing.resolve(saved(chat));
  creating.resolve({ subject: { id: "new", name: "Новый предмет" } });
  await Promise.all([assert.rejects(removing, /профиль изменился/u), assert.rejects(adding, /профиль изменился/u)]);
  assert.deepEqual(h.subjects.value, []);
  assert.equal(h.active.value.id, "b");
  assert.deepEqual(owners, [["/api/chats/save", "alice"], ["/api/subjects/create", "alice"]]);
});

test("пустые чаты принадлежат своим предметам, открытый предмет восстанавливается без записи чата", async () => {
  const calls = [];
  const h = history(async (url, data, owner) => {
    calls.push([url, data, owner]);
    return { subject: { id: data.id, name: data.name } };
  });
  await h.open(inSubjects("alice"));
  const general = h.active.value.id;
  const createId = crypto.randomUUID();
  await h.createSubject("Физика", createId);
  const physics = await h.createSubject("Физика", createId);
  assert.equal(h.subjects.value.filter(s => s.id === createId).length, 1);
  assert.deepEqual(calls, Array(2).fill(["/api/subjects/create", { id: createId, name: "Физика" }, "alice"]));
  h.newChat(physics.id);
  const draft = h.active.value;
  h.newChat();
  assert.equal(h.active.value.id, general);
  h.newChat(physics.id);
  assert.equal(h.active.value, draft);
  draft.draft = "Новая задача";
  await h.moveChat(draft.id, "math");
  assert.equal(h.recent.value[0].subjectId, "math");
  h.newChat("math");
  assert.notEqual(h.active.value.id, draft.id);
  await h.open(inSubjects("alice"));
  assert.equal(h.active.value.subjectId, "math");
  await h.open(account("bob"));
  assert.equal(h.active.value.subjectId, null);
  assert.deepEqual(h.subjects.value, []);
});

test("конфликт переноса применяет папку к новой версии переписки без копии и поддерживает перенос обратно", async () => {
  const writes = [];
  const h = history(async (url, data) => {
    assert.equal(url, "/api/chats/save");
    writes.push([data.id, data.subjectId, data.revision, data.messages[0].text]);
    if (writes.length === 1) throw conflict(record("a", "Новый ответ", 4));
    return saved(data);
  });
  await h.open(inSubjects("alice", [record("a", "Исходный текст")]));
  h.active.value.draft = "Неотправленный вопрос";
  await h.moveChat("a", "db");
  assert.equal(h.active.value.draft, "Неотправленный вопрос");
  assert.deepEqual(h.recent.value.map(c => [c.id, c.subjectId]), [["a", "db"]]);
  await h.moveChat("a", null);
  assert.deepEqual(writes, [["a", "db", 1, "Исходный текст"], ["a", "db", 4, "Новый ответ"], ["a", null, 5, "Новый ответ"]]);
});

test("при одновременном переносе и правке пересечение версий явно сохраняет обе переписки", async () => {
  const pending = deferred();
  const h = history(async (_url, data) => data.id === "a" ? pending.promise : saved(data));
  await h.open(inSubjects("alice", [record("a", "Вопрос")]));
  const chat = h.active.value;
  const moving = h.moveChat(chat.id, "db");
  chat.messages.push(user("Моя правка"));
  h.changed(chat);
  pending.reject(conflict(record("a", "Правка другого устройства", 5)));
  await assert.rejects(moving, /сохранены в копии/u);
  const original = h.chats.value.find(item => item.id === "a");
  assert.equal(original.messages.at(-1).text, "Правка другого устройства");
  assert.equal(original.subjectId, null);
  assert.equal(chat.messages.at(-1).text, "Моя правка");
  assert.equal(chat.subjectId, "db");
  assert.notEqual(chat.id, "a");
});

test("перенос из журнала сохраняет исходный запрос в процессе ответа, включая изменения из другой вкладки", async () => {
  const row = { ...record("a", "Ожидание"), messages: [{ ...user("В работе"), pending: { question: "В работе", model: "demo" } }] };
  const offline = history(async () => { throw new Error("Нет связи."); });
  await offline.open(inSubjects("alice", [row]));
  assert.equal(offline.active.value.messages.at(-1).role, "service");
  await assert.rejects(offline.moveChat("a", "db"), /Нет связи/u);
  const [entry] = JSON.parse(sessionStorage.getItem("teaching-assistant.unsaved.v2.alice"));
  assert.equal(entry.subjectId, "db");
  assert.deepEqual(entry.messages, row.messages);
  const remote = { ...row, revision: 7, messages: [...row.messages, { role: "assistant", text: "Готово", sources: [] }] };
  const writes = [];
  const online = history(async (_url, data) => {
    writes.push([data.revision, data.messages, data.subjectId]);
    if (writes.length === 1) throw conflict(remote);
    return saved(data);
  });
  await online.open(inSubjects("alice", [remote]));
  assert.deepEqual(writes, [[1, row.messages, "db"], [7, remote.messages, "db"]]);
  assert.equal(online.active.value.messages.at(-1).text, "Готово");
  assert.equal(online.active.value.subjectId, "db");
  assert.equal(sessionStorage.getItem("teaching-assistant.unsaved.v2.alice"), null);
});

test("повторный конфликт чистого переноса оставляет последнюю версию и просит повторить перенос", async () => {
  let attempts = 0;
  const h = history(async () => {
    attempts += 1;
    assert.ok(attempts <= 2);
    throw conflict(record("a", "Последняя версия", attempts + 1));
  });
  await h.open(inSubjects("alice", [record("a", "Исходный текст")]));
  await assert.rejects(h.moveChat("a", "db"), /повторите перемещение/u);
  assert.equal(h.active.value.subjectId, null);
  assert.equal(h.active.value.revision, 3);
  assert.deepEqual(h.recent.value.map(c => c.id), ["a"]);
});

test("слишком большой чат можно удалить по последней известной версии после ошибки записи и во время записи", async t => {
  for (const waiting of [false, true]) {
    await t.test(waiting ? "ответ 413 приходит после подтверждения" : "ответ 413 уже получен", async () => {
      const saving = deferred(), calls = [];
      const h = history(async (url, data) => {
        calls.push([url, data.revision]);
        if (url.endsWith("/save")) return saving.promise;
        return deleted(data);
      });
      await h.open(account("alice", [record("a", "Длинный чат", 6)]));
      const chat = h.active.value;
      chat.messages.push(user("Дополнение"));
      const write = h.changed(chat);
      const failure = Object.assign(new Error("История этого чата слишком велика."), { status: 413 });
      if (!waiting) {
        saving.reject(failure);
        await write;
        assert.equal(h.error.value, failure.message);
      }
      const removing = h.remove("a");
      if (waiting) {
        assert.deepEqual(calls, [["/api/chats/save", 6]]);
        saving.reject(failure);
      }
      await removing;
      assert.deepEqual(calls, [["/api/chats/save", 6], ["/api/chats/delete", 6]]);
      assert.equal(h.error.value, "");
      assert.equal(sessionStorage.getItem("teaching-assistant.unsaved.v2.alice"), null);
      assert.deepEqual(h.recent.value, []);
    });
  }
});

test("именованный черновик переживает перезагрузку у владельца и сохраняет имя после первой отправки", async () => {
  const requests = [];
  const api = async (url, body, owner) => {
    requests.push([url, body.title, owner]);
    return saved(body);
  };
  const original = history(api);
  await original.open(inSubjects("alice"));
  original.newChat("db");
  const draft = original.active.value;
  draft.draft = "Вопрос";
  await original.renameChat(draft.id, "  Практикум  ", "");
  draft.draft += " о ключах";
  draft.modelId = "teacher";
  assert.deepEqual(requests, []);

  const restored = history(api);
  await restored.open(inSubjects("bob"));
  assert.deepEqual(restored.recent.value, []);
  await restored.open(inSubjects("alice"));
  restored.select(draft.id);
  const chat = restored.active.value;
  assert.deepEqual([chat.title, chat.draft, chat.subjectId, chat.modelId], ["Практикум", "Вопрос о ключах", "db", "teacher"]);
  chat.draft = "";
  restored.newChat("db");
  assert.notEqual(restored.active.value.id, chat.id);
  chat.messages.push(user("Мой вопрос"));
  await restored.changed(chat);
  assert.deepEqual(requests, [["/api/chats/save", "Практикум", "alice"]]);
  assert.equal(sessionStorage.getItem("teaching-assistant.named-drafts.v1.alice"), null);
});

test("переименование ждёт записи, сохраняет время и записывает запоздалый ответ под новым именем", async () => {
  const first = deferred(), rename = deferred(), started = deferred(), writes = [];
  const initial = record("a", "Урок", 3);
  const h = history(async (url, body, owner) => {
    assert.equal(owner, "alice");
    if (url === "/api/chats/rename") {
      assert.deepEqual(body, { id: "a", expectedTitle: "Урок", title: "Семинар" });
      started.resolve();
      return rename.promise;
    }
    assert.equal(url, "/api/chats/save");
    writes.push(JSON.parse(JSON.stringify(body)));
    return writes.length === 1 ? first.promise : saved(body);
  });
  await h.open(account("alice", [initial, record("b", "Материалы")]));
  const chat = h.active.value;
  chat.busy = true;
  chat.messages.push(user("Следующая тема"));
  h.changed(chat);
  const changing = h.renameChat("a", "Семинар", "Урок");
  const firstResult = saved(writes[0]);
  first.resolve(firstResult);
  await started.promise;
  const renamed = { ...firstResult.chat, title: "Семинар", revision: 5 };
  assert.equal(chat.updatedAt, renamed.updatedAt);
  h.select("b");
  chat.messages.push({ role: "assistant", text: "Тема — ключи" });
  chat.busy = false;
  h.changed(chat);
  assert.equal(writes.length, 1);
  rename.resolve({ chat: renamed });
  await changing;
  await h.flush();
  assert.deepEqual(writes.map(c => [c.id, c.revision, c.title, c.messages.at(-1).text]),
    [["a", 3, "Урок", "Следующая тема"], ["a", 5, "Семинар", "Тема — ключи"]]);
  assert.equal(h.active.value.id, "b");
});

test("переименование в другой вкладке переносится на новую реплику без копирования чата", async () => {
  const original = { ...record("a", "Исходное"), messages: [{ role: "user", text: "Задача" }] };
  const remote = { ...original, revision: 2, title: "Новое", messages: [{ text: "Задача", role: "user" }] };
  const writes = [];
  const h = history(async (_url, body) => {
    writes.push([body.id, body.title, body.revision]);
    if (writes.length === 1) throw conflict(remote);
    return saved(body);
  });
  await h.open(account("alice", [original]));
  const chat = h.active.value;
  chat.messages.push(user("Продолжение"));
  await h.changed(chat);
  assert.deepEqual(writes, [["a", "Исходное", 1], ["a", "Новое", 2]]);
  assert.equal(chat.messages.at(-1).text, "Продолжение");
  assert.equal(h.recent.value.length, 1);
});

test("потерянное подтверждение записи и последующее переименование не создают дубликат", async () => {
  const original = record("a", "Исходное");
  let remote;
  const h = history(async (_url, body) => {
    if (!remote) {
      remote = { ...saved(JSON.parse(JSON.stringify(body))).chat, title: "Курс", revision: 3 };
      throw new Error("Нет связи.");
    }
    if (body.revision < remote.revision) throw conflict(remote);
    return { chat: remote };
  });
  await h.open(account("alice", [original]));
  const chat = h.active.value;
  chat.messages.push(user("Дополнение"));
  await h.changed(chat);
  assert.equal(chat.dirty, true);
  assert.equal(await h.flush(), true);
  assert.deepEqual(h.recent.value.map(item => [item.id, item.title]), [["a", "Курс"]]);
  assert.equal(chat.messages.at(-1).text, "Дополнение");
});

test("конфликт названия чата показывает серверную версию и позволяет подтвердить заново", async () => {
  const initial = record("a", "Старое");
  const remote = { ...initial, title: "Курс", revision: 4 };
  let attempts = 0;
  const h = history(async (url, body) => {
    assert.equal(url, "/api/chats/rename");
    attempts++;
    if (body.expectedTitle !== remote.title) throw renameConflict("title_conflict", { chat: remote });
    return { chat: { ...remote, title: body.title, revision: 5 } };
  });
  await h.open(account("alice", [initial]));
  const chat = h.active.value;
  chat.draft = "Текст";
  await assert.rejects(h.renameChat("a", "Группа", initial.title), { code: "title_conflict" });
  assert.equal(chat.title, remote.title);
  assert.equal(chat.revision, 4);
  await assert.rejects(h.renameChat("a", "Группа", initial.title), { code: "title_conflict" });
  await h.renameChat("a", "Группа", remote.title);
  assert.deepEqual([chat.title, chat.revision, chat.updatedAt, chat.draft], ["Группа", 5, initial.updatedAt, "Текст"]);
  assert.equal(attempts, 2);
});

test("конфликт предмета и повторное подтверждение обновляют имя, сохраняя папку и её чаты", async () => {
  const h = history(async (url, body, owner) => {
    assert.equal(url, "/api/subjects/rename");
    assert.equal(owner, "alice");
    if (body.expectedName !== "SQL") throw renameConflict("subject_conflict", { subject: { id: "db", name: "SQL" } });
    return { subject: { id: body.id, name: body.name } };
  });
  await h.open({ ...account("alice", [{ ...record("a", "Тема"), subjectId: "db" }]), subjects: [{ id: "db", name: "БД" }] });
  await assert.rejects(h.renameSubject("db", "Новая папка", "БД"), { code: "subject_conflict" });
  assert.deepEqual(h.subjects.value, [{ id: "db", name: "SQL" }]);
  await h.renameSubject("db", "Новая папка", "SQL");
  assert.deepEqual(h.subjects.value, [{ id: "db", name: "Новая папка" }]);
  assert.equal(h.active.value.subjectId, "db");
});

test("переименование удалённого чата и поздний ответ не возвращают запись в историю", async () => {
  const response = deferred(), calls = [];
  const h = history((url, body) => { calls.push([url, body.id]); return response.promise; });
  await h.open(account("alice", [record("a", "Урок")]));
  const chat = h.active.value;
  const pending = h.renameChat("a", "Семинар", "Урок");
  chat.messages.push(user("Отложенный ответ"));
  h.changed(chat);
  response.reject(Object.assign(new Error("Этот чат уже удалён."), { code: "chat_deleted" }));
  await assert.rejects(pending, { code: "chat_deleted" });
  await h.changed(chat);
  assert.deepEqual(h.recent.value, []);
  assert.deepEqual(calls, [["/api/chats/rename", "a"]]);
  assert.equal(sessionStorage.getItem("teaching-assistant.unsaved.v2.alice"), null);
});

test("подтверждение удаления после смены профиля очищает именно удалённый именованный черновик владельца", async () => {
  const pending = deferred();
  const h = history((url, _body, owner) => {
    assert.equal(url, "/api/chats/delete");
    assert.equal(owner, "alice");
    return pending.promise;
  });
  await h.open(account("alice"));
  const first = h.active.value;
  first.draft = "Оставить";
  await h.renameChat(first.id, "Первый", "");
  h.newChat();
  const second = h.active.value;
  second.draft = "Удалить";
  await h.renameChat(second.id, "Второй", "");
  const removing = h.remove(second.id);
  await h.open(account("bob"));
  const bob = h.active.value;
  bob.draft = "Личный";
  await h.renameChat(bob.id, "График", "");
  pending.resolve(deleted(second));
  await assert.rejects(removing, /профиль изменился/u);
  assert.deepEqual(h.recent.value.map(item => item.id), [bob.id]);
  await h.open(account("alice"));
  assert.deepEqual(h.recent.value.map(item => item.id), [first.id]);
  assert.equal(h.active.value.draft, "Оставить");
});
