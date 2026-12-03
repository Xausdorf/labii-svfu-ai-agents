import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { once } from "node:events";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm } from "node:fs/promises";
import { createServer } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

const chrome = [
  process.env.CHROME_BIN,
  "/usr/bin/google-chrome", "/usr/bin/chromium",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  process.env.ProgramFiles && join(process.env.ProgramFiles, "Google/Chrome/Application/chrome.exe"),
].find(path => path && existsSync(path));

async function checkInteractions(installOpalTrail) {
  const shell = document.querySelector("main");
  const cleanup = installOpalTrail(shell);
  const trail = () => shell.querySelector(".opal-trail");
  const press = node => node.dispatchEvent(new PointerEvent("pointerdown", {
    bubbles: true, isPrimary: true, pointerType: "mouse", button: 0,
  }));
  const click = node => node.dispatchEvent(new MouseEvent("click", { bubbles: true, detail: 1 }));
  function check(condition, message) { if (!condition) throw new Error(message); }
  function outlines(control) {
    const light = trail()?.getBoundingClientRect();
    const box = control.getBoundingClientRect();
    return light && ["left", "right", "top", "bottom"].every(edge => Math.abs(light[edge] - box[edge]) < 4);
  }
  function finishTrail() {
    for (const effect of trail().getAnimations()) {
      effect.finish();
      effect.dispatchEvent(new Event("finish"));
    }
    check(!trail(), "после завершения анимации остался контур");
  }
  const chat = shell.querySelector(".open-chat");
  const composer = shell.querySelector(".composer");
  const input = composer.querySelector("textarea");
  check(!trail(), "блик запущен при открытии страницы");
  chat.dispatchEvent(new PointerEvent("pointerover", { bubbles: true, pointerType: "mouse" }));
  await new Promise(resolve => setTimeout(resolve, 220));
  check(!trail(), "движение мыши через историю запустило блик");
  window.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab" }));
  chat.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
  check(!trail(), "переход Tab по истории запустил блик до выбора чата");
  press(chat.querySelector("span"));
  check(!trail(), "нажатие перед перетаскиванием запустило блик");
  click(chat.querySelector("span"));
  check(outlines(chat), "блик не обводит выбранный чат");
  const animation = trail().getAnimations()[0];
  press(chat);
  click(chat);
  check(trail().getAnimations().includes(animation), "клик в том же чате перезапустил блик");
  finishTrail();
  press(chat);
  click(chat);
  check(!trail(), "повторное нажатие запустило уже завершившийся блик");

  for (const control of shell.querySelectorAll(".quiet, .composer :is(button, select, label, input), .student-work textarea")) {
    press(control);
    click(control);
    check(!trail(), "второстепенный элемент запустил блик: " + control.outerHTML);
  }
  const modal = shell.querySelector("dialog");
  modal.showModal();
  for (const control of modal.querySelectorAll("button, textarea, select")) {
    press(control);
    click(control);
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab" }));
    control.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    check(!trail(), "поле модального окна запустило блик");
  }
  modal.close();
  window.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab" }));
  input.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
  check(outlines(composer), "ввод с клавиатуры не подсветил строку сообщения");
  finishTrail();
  const slideComposer = shell.querySelector(".slide-composer");
  press(slideComposer.querySelector("textarea"));
  check(!trail(), "касание до отпускания подсветило строку в чате презентации");
  click(slideComposer.querySelector("textarea"));
  check(outlines(slideComposer), "активация строки в чате презентации не подсветила её");
  finishTrail();
  chat.click();
  check(outlines(chat), "активация чата без мыши не запустила блик");
  cleanup();
  press(input);
  click(input);
  check(!trail(), "после размонтирования обработчик остался активен");

  const nativeMatchMedia = window.matchMedia.bind(window);
  window.matchMedia = query => nativeMatchMedia(query.includes("prefers-reduced-motion") ? "all" : query);
  try {
    const cleanupReduced = installOpalTrail(shell);
    press(chat);
    click(chat);
    check(!trail(), "появился блик при уменьшенном движении");
    cleanupReduced();
  } finally { window.matchMedia = nativeMatchMedia; }
}

test("Блик Opal появляется при выборе чата или вводе в строку сообщения", {
  skip: !chrome && !process.env.CI && "Не найден Chrome или Chromium (можно задать CHROME_BIN)",
}, async () => {
  assert.ok(chrome, "Chrome или Chromium необходим для проверки Opal в CI");
  const [source, style] = await Promise.all([
    readFile(new URL("../src/opal-trail.js", import.meta.url)),
    readFile(new URL("../src/themes/opal.css", import.meta.url), "utf8"),
  ]);
  const page = `<!doctype html><meta charset="utf-8"><style>${style}</style>
      <main><aside><button class="open-chat" data-opal-trail="chat"><span>Практика</span></button>
      <button class="quiet">Календарь</button></aside>
      <form class="composer" data-opal-trail="composer"><textarea></textarea><button type="button">Отправить</button>
      <select><option>Модель</option></select><label>Приложить файл<input type="file"></label></form>
      <form class="composer slide-composer" data-opal-trail="composer"><textarea></textarea></form>
      <form class="student-work"><textarea></textarea></form><dialog>
      <button autofocus>Закрыть</button><label>Тема <textarea></textarea></label>
      <label>Модель <select><option>GigaChat</option></select></label></dialog></main>
      <script type="module">
        let result = "passed";
        try {
          const { installOpalTrail } = await import("/opal-trail.js");
          await (${checkInteractions})(installOpalTrail);
        } catch (error) { result = error.stack || error.message; }
        await fetch("/result", { method: "POST", body: result });
      </script>`;
  const report = Promise.withResolvers();
  const requests = new Set();
  const server = createServer(async (req, res) => {
    requests.add(req.method + " " + req.url);
    if (req.method === "GET" && req.url === "/") {
      res.writeHead(200, { "Content-Type": "text/html; charset=utf-8" }).end(page);
    } else if (req.method === "GET" && req.url === "/opal-trail.js") {
      res.writeHead(200, { "Content-Type": "text/javascript; charset=utf-8" }).end(source);
    } else if (req.method === "POST" && req.url === "/result") {
      req.setEncoding("utf8");
      let result = "";
      for await (const chunk of req) result += chunk;
      res.end();
      report.resolve(result);
    } else res.writeHead(404).end();
  });
  const profile = await mkdtemp(join(tmpdir(), "opal-trail-"));
  let browser, closed, timeout;
  let stderr = "";
  try {
    server.listen(0, "127.0.0.1");
    await once(server, "listening");
    browser = spawn(chrome, [
      "--headless", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
      "--disable-background-networking", "--disable-component-update", "--disable-dev-shm-usage", "--no-proxy-server",
      // The isolated Linux CI profile only opens our loopback fixture.
      ...(process.platform === "linux" && (process.env.CI || process.getuid() === 0) ? ["--no-sandbox"] : []),
      "--user-data-dir=" + profile, "http://127.0.0.1:" + server.address().port + "/",
    ], { stdio: ["ignore", "ignore", "pipe"], windowsHide: true });
    browser.stderr.on("data", chunk => { stderr = (stderr + chunk).slice(-1800); });
    browser.on("error", error => report.resolve(error.message));
    closed = new Promise(resolve => browser.once("close", (code, signal) => {
      report.resolve("Chrome завершился до ответа страницы (" + (signal || code) + ")");
      resolve();
    }));
    timeout = setTimeout(() => report.resolve("Chrome не передал результат за 45 секунд"), 45_000);
    const result = await report.promise;
    if (result !== "passed") assert.fail([result, "HTTP: " + [...requests].join(", "), stderr].join("\n"));
  } finally {
    clearTimeout(timeout);
    browser?.kill();
    const forceStop = setTimeout(() => browser?.kill("SIGKILL"), 3000).unref();
    await closed;
    clearTimeout(forceStop);
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
    await rm(profile, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
  }
});
