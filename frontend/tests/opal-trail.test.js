import assert from "node:assert/strict";
import { execFile } from "node:child_process";
import { existsSync } from "node:fs";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";
import { pathToFileURL } from "node:url";
import { promisify } from "node:util";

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
    // Headless dump-dom can keep the document in the background. Deliver the focus event explicitly.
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
  skip: chrome ? false : "Не найден Chrome или Chromium (можно задать CHROME_BIN)",
}, async () => {
  const temp = await mkdtemp(join(tmpdir(), "opal-trail-"));
  try {
    const source = await readFile(new URL("../src/opal-trail.js", import.meta.url));
    const style = await readFile(new URL("../src/themes/opal.css", import.meta.url), "utf8");
    const page = join(temp, "fixture.html");
    await writeFile(page, `<!doctype html><meta charset="utf-8"><style>${style}</style>
      <main><button><svg width="12" height="12"></svg>Календарь</button><dialog>
      <button autofocus>Закрыть</button><label>Тема <textarea></textarea></label>
      <label>Модель <select><option>GigaChat</option></select></label>
      <fieldset><legend>Ваша работа</legend><label for="work">Ответ</label><textarea id="work"></textarea></fieldset>
      <fieldset disabled><input></fieldset><button aria-disabled="true">Далее</button></dialog></main>
      <output></output><script type="module">
        import { installOpalTrail } from "data:text/javascript;base64,${source.toString("base64")}";
        try { (${checkInteractions})(installOpalTrail); document.querySelector("output").textContent = "passed"; }
        catch (error) { document.querySelector("output").textContent = error.message; }
      </script>`);
    const { stdout } = await promisify(execFile)(chrome, [
      "--headless", "--disable-gpu", "--disable-background-networking",
      ...(process.getuid?.() === 0 ? ["--no-sandbox"] : []),
      "--no-first-run", "--user-data-dir=" + join(temp, "profile"), "--dump-dom", pathToFileURL(page).href,
    ], { timeout: 20000, windowsHide: true });
    assert.equal(stdout.match(/<output>([^<]*)<\/output>/)?.[1], "passed");
  } finally {
    await rm(temp, { recursive: true, force: true, maxRetries: 3, retryDelay: 100 });
  }
});
