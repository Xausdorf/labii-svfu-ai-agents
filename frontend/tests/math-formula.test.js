import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { h } from "vue";
import { renderToString } from "vue/server-renderer";
import { createServer } from "vite";

let vite, Formula;
before(async () => {
  vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  ({ default: Formula } = await vite.ssrLoadModule("/src/components/MathFormula.vue"));
});
after(() => vite?.close());

const render = props => renderToString(h(Formula, props));

test("дробь в строке имеет MathML для чтения и одну видимую HTML-версию", async () => {
  const html = await render({ source: String.raw`\frac{1}{n^2}` });
  assert.match(html, /<mfrac>/);
  assert.match(html, /<msup>/);
  assert.match(html, /class="katex-html" aria-hidden="true"/);
  assert.doesNotMatch(html, /math-display|katex-display/);
});

test("вынесенная матрица содержит строки и столбцы в блочной формуле", async () => {
  const html = await render({ source: String.raw`\begin{pmatrix}a&b\\c&d\end{pmatrix}`, display: true });
  assert.match(html, /^<span class="math-formula math-display"/);
  assert.match(html, /<math\b[^>]* display="block"/);
  assert.equal([...html.matchAll(/<mtr>/g)].length, 2);
  assert.equal([...html.matchAll(/<mtd(?:\s|>)/g)].length, 4);
});

test("ошибка и превышение длины показывают исходный текст с разделителями", async () => {
  const source = String.raw`\frac{<пример>}`;
  const html = await render({ source, raw: "$" + source + "$" });
  assert.match(html, /math-fallback/);
  assert.ok(html.includes("$\\frac{&lt;пример&gt;}$"));
  assert.doesNotMatch(html, /<math\b|<пример>/);
  const long = "x+".repeat(2050) + "1";
  const fallback = await render({ source: long });
  assert.ok(fallback.includes(long));
  assert.doesNotMatch(fallback, /<math\b/);
});

test("ссылка остаётся неактивной, определения макросов ограничены одной формулой", async () => {
  const html = await render({ source: String.raw`\href{https://example.org}{reference}` });
  assert.doesNotMatch(html, /<a\b|\shref=/i);
  const definition = await render({ source: String.raw`\gdef\slope{42}\slope` });
  assert.match(definition, /<mn>42<\/mn>/);
  assert.match(await render({ source: String.raw`\slope` }), /math-fallback/);
});
