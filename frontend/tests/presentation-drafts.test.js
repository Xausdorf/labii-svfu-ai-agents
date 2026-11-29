import assert from "node:assert/strict";
import test from "node:test";
import { deletePresentation, editedPresentation, generatedPresentation, presentationPrefix, PresentationConflict, readPresentations, writePresentation } from "../src/presentation-drafts.js";

const lesson = {
  title: "Графы",
  slides: [
    { title: "Графы", body: "Модель городской сети" },
    { title: "Рёбра и вершины", body: "Изобразите перекрёстки вершинами, а улицы рёбрами." },
  ],
};

test("черновик сохраняет текст агента и даёт каждому слайду собственный идентификатор", () => {
  const deck = generatedPresentation(lesson, 0);
  assert.equal(deck.title, lesson.title);
  assert.deepEqual(deck.slides.map(({ title, body }) => ({ title, body })), lesson.slides);
  assert.equal(new Set([deck.id, ...deck.slides.map(s => s.id)]).size, 3);
});

function memoryStorage() {
  const values = new Map();
  return { get length() { return values.size; }, key: i => [...values.keys()][i],
    getItem: key => values.get(key) ?? null, setItem: (key, value) => values.set(key, value), removeItem: key => values.delete(key) };
}

test("снимок учитывает текущий текст и отбрасывает только полностью пустые слайды", () => {
  const deck = generatedPresentation(lesson, 0);
  const changed = { ...deck.slides[0], title: "Маршруты", body: "Правка\nВторая строка" };
  const bodyOnly = { ...deck.slides[1], title: "" };
  const blank = { id: "draft", title: " ", body: "\n" };
  const result = editedPresentation(deck, [blank, changed, bodyOnly, blank]);
  assert.equal(result.title, changed.title);
  assert.deepEqual(result.slides, [changed, bodyOnly]);
  assert.notEqual(result.slides[0], changed);
  assert.equal(deck.title, lesson.title);
  assert.equal(editedPresentation(deck, [bodyOnly]).title, "Презентация");
  assert.throws(() => editedPresentation(deck, [blank]), /хотя бы на один слайд/);
});

test("локальные черновики открываются только в своём профиле и сохраняются независимо", async () => {
  const storage = memoryStorage();
  const first = await writePresentation(storage, "test", generatedPresentation(lesson, 0));
  const second = await writePresentation(storage, "test", generatedPresentation(lesson, 1));
  await writePresentation(storage, "test:2", generatedPresentation(lesson, 0));
  storage.setItem(presentationPrefix("test") + "damaged", "{");
  const title = "Графы и маршруты";
  const revised = await writePresentation(storage, "test", { ...first, title, slides: [{ ...first.slides[0], title, body: "План занятия" }] }, first);
  const mine = readPresentations(storage, "test");
  assert.equal(mine.length, 2);
  assert.deepEqual(mine.find(d => d.id === first.id), revised);
  assert.deepEqual(mine.find(d => d.id === second.id), second);
  assert.equal(readPresentations(storage, "test:2").length, 1);
  assert.deepEqual(readPresentations(storage, "guest"), []);
});

test("удаление затрагивает ровно одну презентацию владельца, повтор безопасен", async () => {
  const storage = memoryStorage();
  const deck = await writePresentation(storage, "teacher", generatedPresentation(lesson, 0));
  const retained = await writePresentation(storage, "teacher", generatedPresentation(lesson, 1));
  const other = await writePresentation(storage, "guest", { ...deck, title: "Презентация гостя" });
  storage.setItem("other-feature", "kept");
  await deletePresentation(storage, "teacher", deck);
  await deletePresentation(storage, "teacher", deck);
  assert.deepEqual(readPresentations(storage, "teacher"), [retained]);
  assert.deepEqual(readPresentations(storage, "guest"), [other]);
  assert.equal(storage.getItem("other-feature"), "kept");
  await assert.rejects(writePresentation(storage, "teacher", { ...deck, title: "Старый редактор" }, deck), PresentationConflict);
  assert.deepEqual(readPresentations(storage, "teacher"), [retained]);
});

test("нельзя удалить новую редакцию по устаревшему подтверждению", async () => {
  const storage = memoryStorage();
  const deck = await writePresentation(storage, "teacher", generatedPresentation(lesson, 0));
  const updated = await writePresentation(storage, "teacher", { ...deck, title: "Добавлено в другой вкладке" }, deck);
  await assert.rejects(deletePresentation(storage, "teacher", deck), PresentationConflict);
  assert.deepEqual(readPresentations(storage, "teacher"), [updated]);
  storage.removeItem = () => { throw new Error("storage unavailable"); };
  await assert.rejects(deletePresentation(storage, "teacher", updated), /storage unavailable/);
  assert.deepEqual(readPresentations(storage, "teacher"), [updated]);
});
