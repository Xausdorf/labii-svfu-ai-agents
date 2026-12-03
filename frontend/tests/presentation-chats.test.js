import assert from "node:assert/strict";
import test from "node:test";
import { useChatHistory } from "../src/chat-history.js";
import { usePresentationChats } from "../src/presentation-chats.js";
import { presentationsForSubject } from "../src/presentation-drafts.js";

function storage(t) {
  const entries = new Map(), previous = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
    getItem: key => entries.get(key) ?? null, setItem: (key, value) => entries.set(key, value), removeItem: key => entries.delete(key),
  } });
  t.after(() => previous ? Object.defineProperty(globalThis, "sessionStorage", previous) : delete globalThis.sessionStorage);
}
const small = "GigaChat/GigaChat-4-37B-A3", large = "GigaChat/GigaChat-4-708B-A41";
const directory = () => ({ defaultId: small, models: [{ id: small }, { id: large }] });
const chat = { id: "c", title: "Нормализация", type: "presentation", subjectId: "db", brief: "Разобрать нормализацию",
  revision: 1, modelId: "local", messages: [] };
const account = { profile: { id: "owner" }, subjects: [{ id: "db", name: "Базы данных" }], chats: [chat], presentations: [] };
const slides = [{ id: "s", title: "Нормализация", body: "Шаги преобразования" }];
const deck = { id: "c", chatId: "c", subjectId: "db", theme: "cobalt", revision: 1, slides };
const reply = { chat: { ...chat, revision: 2, messages: [{ role: "user", text: chat.brief },
  { role: "assistant", text: "Готово", presentationId: "c" }] }, presentation: deck };

test("после обрыва и перезагрузки повтор использует тот же запрос и обновляет карточку исходного чата", async t => {
  storage(t);
  const bodies = [];
  const post = async (url, body, owner) => {
    assert.equal(url, "/api/presentation-chats/turn");
    assert.equal(owner, "owner");
    bodies.push({ ...body });
    if (bodies.length === 1) throw Error("Нет связи");
    return reply;
  };
  const history = useChatHistory(post, () => "demo");
  await history.open(account);
  const first = usePresentationChats(history, post, directory); first.load(account);
  history.active.value.modelId = large;
  await first.turn(history.active.value, chat.brief);
  assert.equal(first.turns.value.get(chat.id).error, "Нет связи");
  await history.open(account);
  const resumed = usePresentationChats(history, post, directory); resumed.load(account);
  const pending = resumed.turns.value.get(chat.id).body;
  history.active.value.modelId = small;
  await resumed.turn(history.active.value, pending.question, true);
  assert.equal(bodies[0].model, large);
  assert.deepEqual(bodies[1], bodies[0]);
  assert.equal(history.active.value.messages.at(-1).presentationId, deck.id);
  assert.equal(history.active.value.revision, 2);
  assert.deepEqual(resumed.decks.value, [deck]);
  assert.equal(resumed.turns.value.size, 0);
});

test("после отказа провайдера повтор той же моделью сохраняет ключ, а явная отправка другой создаёт новый", async t => {
  storage(t);
  const bodies = [];
  const post = async (_url, body) => {
    bodies.push({ ...body });
    if (bodies.length < 3) throw Object.assign(Error("Модель недоступна"), { data: { code: "provider_unavailable" } });
    return reply;
  };
  const history = useChatHistory(post);
  await history.open(account);
  const presentations = usePresentationChats(history, post, directory);
  presentations.load(account);
  history.active.value.modelId = small;
  await presentations.turn(history.active.value, chat.brief);
  await presentations.turn(history.active.value, chat.brief, true);
  assert.deepEqual(bodies[1], bodies[0]);

  await history.open(account);
  const resumed = usePresentationChats(history, post, directory);
  resumed.load(account);
  const pending = resumed.turns.value.get(chat.id);
  assert.equal(pending.code, "provider_unavailable");
  assert.equal(pending.error, "Модель недоступна");
  history.active.value.modelId = large;
  assert.equal(bodies.length, 2);
  await resumed.turn(history.active.value, pending.body.question, true);
  const [first, , switched] = bodies;
  assert.notEqual(switched.requestId, first.requestId);
  assert.deepEqual(switched, { ...first, model: large, requestId: switched.requestId });
  assert.equal(resumed.turns.value.size, 0);
});

test("устаревшая модель в незавершённой презентации заменяется на модель по умолчанию", async t => {
  storage(t);
  const old = { chatId: chat.id, question: chat.brief, requestId: "preserved", expectedRevision: 1, model: "local", modelId: "demo" };
  sessionStorage.setItem("teaching-assistant.presentation-turn:owner:c", JSON.stringify(old));
  let sent;
  const post = async (_url, body) => { sent = body; return reply; };
  const history = useChatHistory(post);
  await history.open(account);
  const presentations = usePresentationChats(history, post, directory);
  presentations.load(account);
  await presentations.turn(history.active.value, old.question, true);
  assert.equal(sent.model, small);
  assert.ok(!("modelId" in sent));
  assert.equal(sent.requestId, old.requestId);
});

test("поздний ответ при смене аккаунта не попадает в чужую историю или полку", async t => {
  storage(t);
  let resolve;
  const post = () => new Promise(done => { resolve = done; });
  const history = useChatHistory(post, () => "demo"), decks = usePresentationChats(history, post);
  await history.open(account); decks.load(account);
  const turn = decks.turn(history.active.value, chat.brief);
  const other = { profile: { id: "other" }, chats: [], subjects: [] };
  await history.open(other); decks.load(other);
  resolve(reply); await turn;
  assert.deepEqual(decks.decks.value, []);
  assert.equal(history.chats.value.some(item => item.id === chat.id), false);
  assert.equal(decks.turns.value.size, 0);
});

test("конфликт восстанавливает серверные слайды и сохраняет незавершённый ввод", async t => {
  storage(t);
  const post = async () => { throw Object.assign(Error("Проверьте новую версию"), { data: reply }); };
  const history = useChatHistory(post, () => "demo"), decks = usePresentationChats(history, post);
  await history.open(account); decks.load(account);
  history.active.value.draft = "Следующее пожелание";
  await decks.turn(history.active.value, "Добавь определение");
  assert.equal(history.active.value.draft, "Следующее пожелание");
  assert.equal(history.active.value.revision, 2);
  assert.deepEqual(decks.decks.value, [deck]);
  assert.equal(decks.turns.value.get("c").body, undefined);
});

test("предмет отбирает свои слайды, общая полка также показывает старые локальные презентации", () => {
  const legacy = { title: "Локальный черновик" }, math = { ...deck, id: "d", subjectId: "math" };
  const all = [legacy, math, deck];
  assert.deepEqual(presentationsForSubject(all, "db"), [deck]);
  assert.deepEqual(presentationsForSubject(all, "missing"), []);
  assert.deepEqual(presentationsForSubject(all, null), all);
});
