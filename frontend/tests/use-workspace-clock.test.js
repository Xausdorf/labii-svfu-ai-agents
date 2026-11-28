import assert from "node:assert/strict";
import test from "node:test";
import { effectScope, nextTick, ref } from "vue";
import { currentMinute } from "../src/calendar.js";
import { useWorkspaceClock } from "../src/use-workspace-clock.js";

test("живые часы идут от времени сервера, переходят через полночь в Якутске и догоняют время после сна", async t => {
  const workspace = ref(null), scope = effectScope(), pending = new Map();
  const browser = new EventTarget(), page = Object.assign(new EventTarget(), { visibilityState: "visible" });
  const previousWindow = globalThis.window, previousDocument = globalThis.document;
  globalThis.window = browser;
  globalThis.document = page;
  let elapsed = 0, lastId = 0;
  const clock = scope.run(() => useWorkspaceClock(workspace, {
    now: () => Date.UTC(2035, 4, 10) + elapsed, // Client and server start on very different dates.
    setTimeout(callback, delay) {
      const id = ++lastId;
      pending.set(id, { callback, at: elapsed + delay });
      return id;
    },
    clearTimeout: id => pending.delete(id),
  }));
  t.after(() => {
    scope.stop();
    if (previousWindow === undefined) delete globalThis.window; else globalThis.window = previousWindow;
    if (previousDocument === undefined) delete globalThis.document; else globalThis.document = previousDocument;
  });
  function expectTime(day, minute) {
    assert.equal(clock.day.value, day);
    assert.equal(currentMinute(day, clock.now.value), minute);
  }
  assert.equal(pending.size, 0);
  workspace.value = { clockMode: "live", day: "2027-01-03", now: "2027-01-03T14:59:48Z" };
  await nextTick();
  expectTime("2027-01-03", 23 * 60 + 59);
  assert.equal(pending.size, 1);
  const [[id, timer]] = pending;
  assert.ok(timer.at >= 12_000 && timer.at < 13_000, "Следующий тик на границе минуты сервера");
  elapsed = timer.at;
  pending.delete(id);
  timer.callback();
  await nextTick();
  expectTime("2027-01-04", 0);
  assert.equal(pending.size, 1);

  elapsed = 2 * 3_600_000;
  browser.dispatchEvent(new Event("focus"));
  await nextTick();
  expectTime("2027-01-04", 1 * 60 + 59);
  elapsed += 3 * 60_000;
  page.dispatchEvent(new Event("visibilitychange"));
  await nextTick();
  expectTime("2027-01-04", 2 * 60 + 2);
  assert.equal(pending.size, 1);

  for (const clockMode of ["demo", undefined]) {
    workspace.value = { clockMode, day: "2026-12-02", now: "2026-12-02T08:00:00+09:00" };
    await nextTick();
    assert.equal(pending.size, 0);
    elapsed += 2 * 86_400_000;
    browser.dispatchEvent(new Event("focus"));
    await nextTick();
    expectTime("2026-12-02", 8 * 60);
    assert.equal(pending.size, 0);
  }
  workspace.value = { clockMode: "live", day: "2028-02-29", now: "2028-02-29T04:05:00+09:00" };
  await nextTick();
  expectTime("2028-02-29", 4 * 60 + 5);
  assert.equal(pending.size, 1);
  scope.stop();
  browser.dispatchEvent(new Event("focus"));
  page.dispatchEvent(new Event("visibilitychange"));
  assert.equal(pending.size, 0);
});
