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

// Run in a browser to exercise native input descendants, top-layer layout and event delegation.
function checkInteractions(installOpalTrail) {
  const shell = document.querySelector("main");
  const cleanup = installOpalTrail(shell);
  const trail = () => shell.querySelector(".opal-trail");
  const press = node => node.dispatchEvent(new PointerEvent("pointerdown", {
    bubbles: true, isPrimary: true, pointerType: "mouse", button: 0,
  }));
  function check(condition, message) { if (!condition) throw new Error(message); }
  function outlines(control) {
    const light = trail()?.getBoundingClientRect();
    const box = control.getBoundingClientRect();
    return light && ["left", "right", "top", "bottom"].every(edge => Math.abs(light[edge] - box[edge]) < 4);
  }
  const button = shell.querySelector("button");
  press(button);
  check(outlines(button), "блик не обводит обычную кнопку");
  const animation = trail().getAnimations()[0];
  press(button.querySelector("svg"));
  check(trail().getAnimations().includes(animation), "клик на иконке перезапустил анимацию той же кнопки");
  for (const effect of trail().getAnimations()) {
    effect.finish();
    effect.dispatchEvent(new Event("finish"));
  }
  check(!trail(), "после завершения анимации остался контур");
  press(button);
  check(!trail(), "повторное нажатие запустило уже завершившийся блик");

  const modal = shell.querySelector("dialog");
  modal.showModal();
  for (const control of modal.querySelectorAll("textarea, select")) {
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "Tab" }));
    control.focus();
    // Headless browsers can keep the document in the background.
    control.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));
    check(modal.contains(trail()) && outlines(control), "блик не совпадает с полем " + control.localName + ": " +
      JSON.stringify([control.getBoundingClientRect(), trail()?.getBoundingClientRect()]));
    check(!control.contains(trail()), "блик смонтирован внутри нативного поля");
  }
  const previous = trail().getAnimations()[0];
  for (const control of modal.querySelectorAll(":disabled, [aria-disabled=true]")) press(control);
  check(trail().getAnimations().includes(previous), "недоступный элемент перехватил блик");

  modal.close();
  press(button);
  check(outlines(button), "возврат из формы не подсветил предыдущую кнопку");
  cleanup();
  press(button);
  check(!trail(), "после размонтирования обработчик остался активен");
}

test("Opal следует за активным контролом и полями нативного модального окна", {
  skip: !chrome && !process.env.CI && "Не найден Chrome или Chromium (можно задать CHROME_BIN)",
}, async () => {
  assert.ok(chrome, "Chrome или Chromium необходим для проверки Opal в CI");
  const [source, style] = await Promise.all([
    readFile(new URL("../src/opal-trail.js", import.meta.url)),
    readFile(new URL("../src/themes/opal.css", import.meta.url), "utf8"),
  ]);
  const page = `<!doctype html><meta charset="utf-8"><style>${style}</style>
      <main><button><svg width="12" height="12"></svg>Календарь</button><dialog>
      <button autofocus>Закрыть</button><label>Тема <textarea></textarea></label>
      <label>Модель <select><option>GigaChat</option></select></label>
      <fieldset><legend>Ваша работа</legend><label for="work">Ответ</label><textarea id="work"></textarea></fieldset>
      <fieldset disabled><input></fieldset><button aria-disabled="true">Далее</button></dialog></main>
      <script type="module">
        let result = "passed";
        try {
          const { installOpalTrail } = await import("/opal-trail.js");
          (${checkInteractions})(installOpalTrail);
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
