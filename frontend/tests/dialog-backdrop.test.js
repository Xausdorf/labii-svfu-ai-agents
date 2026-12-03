import assert from "node:assert/strict";
import test from "node:test";
import { dialogBackdrop } from "../src/dialog-backdrop.js";

class Dialog extends EventTarget {
  localName = "dialog";
  open = true;
  getBoundingClientRect() { return { left: 100, top: 100, right: 300, bottom: 220 }; }
  close() { this.open = false; }
}

function send(dialog, type, part = "outside", overrides = {}) {
  const event = {
    currentTarget: dialog, target: part === "child" ? {} : dialog,
    clientX: part === "outside" ? 45 : 102, clientY: 105,
    isPrimary: true, pointerId: 7, pointerType: "mouse", button: 0, detail: 1,
    preventDefault() { this.prevented = true; }, stopPropagation() { this.stopped = true; },
    ...overrides,
  };
  dialogBackdrop[type](event);
  return event;
}

test("только завершённый клик по фону запрашивает закрытие и поглощается модальным окном", () => {
  const dialog = new Dialog();
  let requests = 0;
  dialog.requestClose = () => { requests++; };
  send(dialog, "pointerdown");
  send(dialog, "pointerup");
  assert.equal(requests, 0);
  const click = send(dialog, "click");
  assert.equal(requests, 1);
  assert.ok(click.prevented && click.stopped);
  send(dialog, "click");
  assert.equal(requests, 1);
});

test("перенос указателя через границу, клик в отступ или по дочерней форме сохраняют окно", () => {
  for (const [from, to] of [["child", "outside"], ["padding", "outside"], ["outside", "child"],
                            ["outside", "padding"], ["padding", "padding"], ["child", "child"]]) {
    const dialog = new Dialog();
    send(dialog, "pointerdown", from);
    send(dialog, "pointerup", to);
    const click = send(dialog, "click");
    assert.ok(dialog.open, from + " → " + to);
    assert.ok(!click.stopped);
  }
});

test("отмена жеста, контекстное меню, другая кнопка, второй контакт или другой pointerId не закрывают окно", () => {
  const interruptions = [
    () => {},
    d => send(d, "pointerup", "outside", { pointerId: 8 }),
    d => send(d, "pointerup", "outside", { button: 2 }),
    d => { send(d, "pointercancel"); send(d, "pointerup"); },
    d => { send(d, "contextmenu"); send(d, "pointerup"); },
    d => { send(d, "pointerdown", "outside", { pointerId: 8, isPrimary: false }); send(d, "pointerup"); },
    d => { send(d, "pointerdown", "outside", { button: 2 }); send(d, "pointerup"); },
  ];
  for (const interrupt of interruptions) {
    const dialog = new Dialog();
    send(dialog, "pointerdown");
    interrupt(dialog);
    send(dialog, "click");
    assert.ok(dialog.open);
  }
  for (const click of [{ detail: 0 }, { pointerId: 11 }]) {
    const dialog = new Dialog();
    send(dialog, "pointerdown");
    send(dialog, "pointerup");
    send(dialog, "click", "outside", click);
    assert.ok(dialog.open);
  }
});

test("резервный cancel не всплывает и уважает отмену, затем закрывает только выбранное окно", () => {
  const child = new Dialog();
  const parent = new Dialog();
  child.addEventListener("cancel", event => {
    assert.equal(event.bubbles, false);
    assert.equal(event.cancelable, true);
    event.preventDefault();
  }, { once: true });
  for (const expectOpen of [true, false]) {
    for (const type of ["pointerdown", "pointerup"]) {
      send(child, type, "outside", { pointerType: "touch" });
      send(parent, type, "outside", { pointerType: "touch", target: child });
    }
    // Older engines dispatch a MouseEvent without pointer metadata after a tap.
    send(child, "click", "outside", { pointerType: undefined, pointerId: undefined });
    assert.equal(child.open, expectOpen);
    assert.ok(parent.open);
  }
});

test("автоматический popover сохраняет собственную обработку фонового клика", () => {
  const popover = new Dialog();
  popover.localName = "div";
  for (const type of ["pointerdown", "pointerup", "click"]) send(popover, type);
  assert.ok(popover.open);
});
