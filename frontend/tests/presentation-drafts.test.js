import assert from "node:assert/strict";
import test from "node:test";
import { generatedPresentation, presentationPrefix, readPresentations, writePresentation } from "../src/presentation-drafts.js";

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

test("локальные черновики открываются только в своём профиле и сохраняются независимо", () => {
  const values = new Map();
  const storage = { get length() { return values.size; }, key: i => [...values.keys()][i],
    getItem: key => values.get(key), setItem: (key, value) => values.set(key, value) };
  const first = writePresentation(storage, "test", generatedPresentation(lesson, 0));
  const second = writePresentation(storage, "test", generatedPresentation(lesson, 1));
  writePresentation(storage, "test:2", generatedPresentation(lesson, 0));
  storage.setItem(presentationPrefix("test") + "damaged", "{");
  const title = "Графы и маршруты";
  const revised = writePresentation(storage, "test", { ...first, title, slides: [{ ...first.slides[0], title, body: "План занятия" }] });
  const mine = readPresentations(storage, "test");
  assert.equal(mine.length, 2);
  assert.deepEqual(mine.find(d => d.id === first.id), revised);
  assert.deepEqual(mine.find(d => d.id === second.id), second);
  assert.equal(readPresentations(storage, "test:2").length, 1);
  assert.deepEqual(readPresentations(storage, "guest"), []);
});
