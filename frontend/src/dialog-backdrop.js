// Native backdrops report the dialog itself as the target, as does its padding.
const presses = new WeakMap();

function onBackdrop(event) {
  const dialog = event.currentTarget;
  if (event.target !== dialog || dialog.localName !== "dialog" || !dialog.open) return false;
  const { left, right, top, bottom } = dialog.getBoundingClientRect();
  return event.clientX < left || event.clientX >= right || event.clientY < top || event.clientY >= bottom;
}

function reset(event) {
  presses.delete(event.currentTarget);
}

// Use v-on="dialogBackdrop" alongside the dialog's existing cancel/close handlers.
export const dialogBackdrop = {
  pointerdown(event) {
    reset(event);
    if (event.isPrimary && event.button === 0 && onBackdrop(event)) {
      presses.set(event.currentTarget, { pointerId: event.pointerId, released: false });
    }
  },
  pointerup(event) {
    const press = presses.get(event.currentTarget);
    if (press && event.isPrimary && event.button === 0 && event.pointerId === press.pointerId && onBackdrop(event)) {
      press.released = true;
    } else {
      reset(event);
    }
  },
  pointercancel: reset,
  contextmenu: reset,
  click(event) {
    const dialog = event.currentTarget;
    const press = presses.get(dialog);
    reset(event);
    if (!press?.released || event.target !== dialog || event.button !== 0 || event.detail === 0
        || (event.pointerType && event.pointerId !== press.pointerId) || !dialog.open) return;

    // Keep the modal in the top layer through pointerup; consume the actual click
    // before restoring focus or revealing any interactive elements underneath.
    event.preventDefault();
    event.stopPropagation();
    if (typeof dialog.requestClose === "function") {
      dialog.requestClose();
    } else if (dialog.dispatchEvent(new Event("cancel", { cancelable: true })) && dialog.open) {
      dialog.close();
    }
  },
};
