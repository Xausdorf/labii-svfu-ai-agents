import assert from "node:assert/strict";
import test from "node:test";
import { h } from "vue";
import { renderToString } from "vue/server-renderer";
import { createServer } from "vite";

test("гость видит регистрацию только при явном разрешении сервера", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: Account } = await vite.ssrLoadModule("/src/components/AccountView.vue");
  const render = flags => renderToString(h(Account, { profile: { guest: true }, action() {}, ...flags }));
  for (const flags of [{}, { registrationOpen: false }]) {
    const form = await render(flags);
    assert.doesNotMatch(form, /Регистрация|Создать аккаунт|Действие с аккаунтом/);
    assert.match(form, /autocomplete="current-password"/);
    assert.match(form, />Войти</);
    assert.match(form, /Забыли пароль/);
  }
  assert.match(await render({ registrationOpen: true }), />Регистрация</);
});
