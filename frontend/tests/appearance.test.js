import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { runInNewContext } from "node:vm";

const html = readFileSync(new URL("../index.html", import.meta.url), "utf8");
const prepaint = html.match(/<script>([\s\S]*?)<\/script>/)[1];

function beforeMount(getItem, search = "") {
  const attributes = new Map();
  const documentElement = { dataset: {}, setAttribute: (name, value) => attributes.set(name, value) };
  runInNewContext(prepaint, {
    document: { documentElement },
    location: { search },
    localStorage: { getItem },
    URLSearchParams,
  });
  return { ...documentElement.dataset, lowVision: attributes.has("data-low-vision") };
}

test("режим для слабовидящих и цветовая схема восстанавливаются независимо до загрузки Vue", () => {
  const preferences = new Map([
    ["teaching-assistant.low-vision", "on"],
    ["teaching-assistant.theme", "dark"],
  ]);
  const load = () => beforeMount(key => preferences.get(key) ?? null);
  assert.deepEqual(load(), { theme: "dark", lowVision: true });
  preferences.set("teaching-assistant.low-vision", "off");
  assert.deepEqual(load(), { theme: "dark", lowVision: false });
});

test("при недоступном хранилище используется системная схема", () => {
  const state = beforeMount(() => { throw new Error("Storage disabled"); });
  assert.deepEqual(state, { lowVision: false });
});

test("старые ссылки на макеты открывают основной чат", () => {
  const getItem = key => key === "teaching-assistant.theme" ? "dark" : null;
  assert.deepEqual(beforeMount(getItem, "?layout=focus"), beforeMount(getItem, ""));
  assert.deepEqual(beforeMount(getItem, "?layout=notebook"), beforeMount(getItem, ""));
});
