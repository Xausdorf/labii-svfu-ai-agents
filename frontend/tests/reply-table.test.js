import assert from "node:assert/strict";
import test from "node:test";
import { h } from "vue";
import { renderToString } from "vue/server-renderer";
import { readReplyTable, startsReplyTable } from "../src/components/reply-table.js";

test("заголовки, направление колонок и исходный текст проходят через inline-рендерер", async () => {
  const lines = [
    "Расчёт оценок",
    "| Показатель | Формула | Баллы |",
    "| :--- | :---: | ---: |",
    "| `a|b` | \\(\\lvert x\\rvert + |y|\\) | 6 |",
    "| Вывод \\| проверка | ``код `a|b` `` | 4 |",
    "| Норма | $\\|x\\| + |y|$ | 8 |",
    "После таблицы",
  ];
  const cells = [];
  assert.equal(startsReplyTable(lines, 1), true);
  const { node, next } = readReplyTable(lines, 1, cell => {
    cells.push(cell);
    return [h("span", cell)];
  });
  assert.equal(next, 6);
  assert.deepEqual(cells, ["Показатель", "Формула", "Баллы", "`a|b`", "\\(\\lvert x\\rvert + |y|\\)", "6",
    "Вывод | проверка", "``код `a|b` ``", "4", "Норма", "$\\|x\\| + |y|$", "8"]);
  const result = await renderToString(node);
  assert.match(result, /<div class="reply-table" role="region" aria-label="Таблица ответа" tabindex="0"><table><thead><tr>/);
  assert.match(result, /<th scope="col" style="text-align:left;"><span>Показатель/);
  assert.match(result, /<th scope="col" style="text-align:center;"><span>Формула/);
  assert.match(result, /<td style="text-align:right;"><span>6<\/span><\/td>/);
});

test("обычный текст, нечёткая шапка и лишние ячейки сохраняются для следующего блока", () => {
  for (const lines of [
    ["Важный вывод", "---"], ["A | B", "--- | не разделитель"], ["A | B", "| --- |"],
    ["Только `A|B`", "| --- |"], ["| A | B |"],
  ]) {
    assert.equal(startsReplyTable(lines, 0), false);
    assert.equal(readReplyTable(lines, 0, () => assert.fail("Преждевременный рендер")), null);
  }
  const lines = ["Курс | Тема", "--- | ---", "БД | JOIN", "Раз | два | три"];
  assert.equal(readReplyTable(lines, 0, cell => [cell]).next, 3);
  assert.equal(startsReplyTable(["| Тема |", "| --- |"], 0), true);
});
