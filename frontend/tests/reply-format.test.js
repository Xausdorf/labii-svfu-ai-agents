import assert from "node:assert/strict";
import test from "node:test";
import { h } from "vue";
import { renderToString } from "vue/server-renderer";
import { renderReply } from "../src/components/reply-format.js";

const html = text => renderToString(h("div", renderReply(text)));

test("расписание сохраняет абзацы и переносы внутри занятия", async () => {
  const slot = "09:00–10:30 · Базы данных, ИС-21\nSQL JOIN · практика · аудитория А-305";
  assert.equal(await html("Расписание\r\n\r\n" + slot), "<div><p>Расписание</p><p>" + slot + "</p></div>");
});

test("план занятия сохраняет нумерацию, вложенный список и выделение", async () => {
  const text = "## Практика\n3. **Сдайте `JOIN.sql`**\n   - Вывод по *двум* запросам\n4. Назначьте срок";
  const result = await html(text);
  assert.match(result, /<h2>Практика<\/h2><ol start="3">/);
  assert.match(result, /<strong>Сдайте <code>JOIN.sql<\/code><\/strong>/);
  assert.match(result, /<ul><li><p>Вывод по <em>двум<\/em> запросам<\/p><\/li><\/ul>/);
});

test("SQL копируется с исходными отступами и символами, даже без ограды", async () => {
  const query = "SELECT *\n  FROM student_data\n WHERE points < 4;";
  const result = await html("Пример\n" + query + "\nПояснение");
  assert.equal(result, "<div><p>Пример</p><pre><code>" + query.replace("<", "&lt;") + "</code></pre><p>Пояснение</p></div>");
  assert.match(await html("~~~~sql\n" + query + "\n~~~\n"), /&lt; 4;\n~~~\n<\/code><\/pre>/);
});

test("ссылки на материалы открываются, HTML остаётся текстом", async () => {
  const result = await html("<b>метка</b> [материал](https://example.invalid/) и student_id");
  assert.ok(result.includes('&lt;b&gt;метка&lt;/b&gt; <a href="https://example.invalid/" target="_blank" rel="noopener noreferrer">материал</a> и student_id'));
  assert.equal(await html(""), "<div></div>");
});

test("цитата сохраняет вложенные абзацы, уровни заголовков не пропускаются", async () => {
  const result = await html("### Тема\nВведение\n> Первый\n>\n> **Второй**\n##### Пример\n## Далее");
  assert.equal(result, "<div><h2>Тема</h2><p>Введение</p><blockquote><p>Первый</p><p><strong>Второй</strong></p></blockquote><h3>Пример</h3><h2>Далее</h2></div>");
});

test("ссылки сохраняют форматирование подписи, опасные адреса и примеры кода остаются текстом", async () => {
  const result = await html("**[курс `SQL`](https://example.org/one_(two))** [раздел](/api/materials?source=id) [a](javascript:alert(1)) [b](//outside.invalid) [c](/\\outside.invalid) `[d](/demo)`");
  assert.match(result, /<strong><a [^>]*>курс <code>SQL<\/code><\/a><\/strong>/);
  assert.match(result, /href="https:\/\/example.org\/one_\(two\)"/);
  assert.match(result, /href="\/api\/materials\?source=id"/);
  assert.equal(result.match(/<a /g).length, 2);
  assert.match(result, /<code>\[d\]\(\/demo\)<\/code>/);
});

async function withMath(text) {
  const seen = [];
  const nodes = renderReply(text, { math(token) {
    seen.push(token);
    return h("span", { class: token.display ? "display" : "inline" }, token.tex);
  } });
  return { seen, markup: await renderToString(h("div", nodes)) };
}

test("формулы внутри заголовка, списка и выделения получают исходный TeX", async () => {
  const { seen, markup } = await withMath("# Для $x_i$ и \\(y_2\\)\n- **Ответ $a*b*c$**");
  assert.deepEqual(seen, [
    { tex: "x_i", display: false, raw: "$x_i$" }, { tex: "y_2", display: false, raw: "\\(y_2\\)" },
    { tex: "a*b*c", display: false, raw: "$a*b*c$" },
  ]);
  assert.match(markup, /<h2>Для <span class="inline">x_i<\/span>/);
  assert.match(markup, /<strong>Ответ <span class="inline">a\*b\*c<\/span><\/strong>/);
});

test("блочные формулы сохраняют строки TeX и отделяются от соседних абзацев", async () => {
  const aligned = "\\[\n\\begin{aligned}\nf(x) &= x^2 \\\\\n\n- 2x\n\\end{aligned}\n\\]";
  const text = "Уравнения\n" + aligned + "\n$$x+y$$\nСледовательно, $$z=0$$.";
  const { seen, markup } = await withMath(text);
  assert.deepEqual(seen, [
    { tex: aligned.slice(2, -2), raw: aligned, display: true },
    { tex: "x+y", raw: "$$x+y$$", display: true }, { tex: "z=0", raw: "$$z=0$$", display: true },
  ]);
  assert.match(markup, /^<div><p>Уравнения<\/p><span class="display">/);
  assert.match(markup, /<span class="display">x\+y<\/span><p>Следовательно, <span class="display">z=0<\/span>\.<\/p>/);
  assert.equal((await withMath("$$\na+b\n\n- c\n$$")).seen[0].tex, "\na+b\n\n- c\n");
});

test("доллары в ценах, экранирование и незакрытые разделители не запускают рендеринг", async () => {
  const text = "Цены $5, $12.50 и 20$. Запись \\$x\\$ и \\\\(y\\\\). Затем $2+2$ и $один.";
  const { seen, markup } = await withMath(text);
  assert.deepEqual(seen.map(node => node.tex), ["2+2"]);
  assert.ok(markup.includes("Цены $5, $12.50 и 20$. Запись $x$ и \\\\(y\\\\)."));
  const malformed = "Неполное \\(x + 1.\n\\[\n\n# Дальше\n$$   $$";
  assert.deepEqual((await withMath(malformed)).seen, []);
  assert.ok((await html(malformed)).includes("<h2>Дальше</h2>"));
  assert.equal(await html("Вот $x_i < y$"), "<div><p>Вот $x_i &lt; y$</p></div>");
});

test("формулы и разделители остаются буквальными внутри кода и SQL", async () => {
  const text = "`$a$` и ``` `\\(x\\)` ```\n~~~tex\n---\n$$code$$\n~~~\n---\nSELECT '$sql$';\n$ок$";
  const { seen, markup } = await withMath(text);
  assert.deepEqual(seen.map(node => node.tex), ["ок"]);
  assert.ok(markup.includes("<code>$a$</code>"));
  assert.ok(markup.includes('<pre data-language="tex"><code>---\n$$code$$</code></pre><hr>'));
  assert.ok(markup.includes("SELECT &#39;$sql$&#39;;"));
  const multiline = await withMath("Пример `значение\n$x$` и $y$.");
  assert.deepEqual(multiline.seen.map(node => node.tex), ["y"]);
  assert.ok(multiline.markup.includes("<code>значение\n$x$</code>"));
});

test("таблица после текста сохраняет формулы, а сбой рендера одной ячейки оставляет её исходник", async () => {
  const text = "Примеры\n| Выражение | Запись |\n| --- | --- |\n| $x_1$ | \\(x < 3\\) |\nПосле таблицы";
  const nodes = renderReply(text, { math({ tex }) {
    if (tex.includes("<")) throw new Error("formula error");
    return h("b", tex);
  } });
  const markup = await renderToString(h("div", nodes));
  assert.match(markup, /<p>Примеры<\/p><div class="reply-table"/);
  assert.match(markup, /<td[^>]*><b>x_1<\/b><\/td><td[^>]*>\\\(x &lt; 3\\\)<\/td>/);
  assert.match(markup, /<\/table><\/div><p>После таблицы<\/p>/);
});
