<script setup>
import { dialogBackdrop } from "../dialog-backdrop.js";
import { onBeforeUnmount, ref, useId } from "vue";
import Icon from "./Icon.vue";

defineProps({ deck: { type: Object, required: true } });
const emit = defineEmits(["remove"]);
const id = useId();
const trigger = ref(null), panel = ref(null), item = ref(null), expanded = ref(false);
const nativePopover = typeof HTMLElement !== "undefined" && "showPopover" in HTMLElement.prototype;

function stopTracking() {
  window.removeEventListener("scroll", dismissOnMove, true);
  window.removeEventListener("resize", dismissOnMove);
}

function close(restoreFocus = true) {
  if (!expanded.value) return;
  if (nativePopover) panel.value.hidePopover();
  else panel.value.close();
  expanded.value = false;
  stopTracking();
  if (restoreFocus) trigger.value?.focus({ preventScroll: true });
}

function dismissOnMove(event) {
  if (event.target === window || event.target.contains?.(trigger.value)) close();
}

function positionAndFocus() {
  const menu = panel.value;
  const anchor = trigger.value.getBoundingClientRect();
  const gap = 6, edge = 8;
  const left = Math.max(edge, Math.min(anchor.right - menu.offsetWidth, document.documentElement.clientWidth - menu.offsetWidth - edge));
  const top = anchor.bottom + gap + menu.offsetHeight <= window.innerHeight - edge
    ? anchor.bottom + gap : Math.max(edge, anchor.top - menu.offsetHeight - gap);
  Object.assign(menu.style, { left: left + "px", top: top + "px" });
  expanded.value = true;
  item.value.focus({ preventScroll: true });
  window.addEventListener("scroll", dismissOnMove, true);
  window.addEventListener("resize", dismissOnMove);
}

function onToggle(event) {
  if (nativePopover && event.newState === "closed") { expanded.value = false; stopTracking(); }
}

function toggleMenu() {
  if (expanded.value) { close(); return; }
  if (nativePopover) panel.value.showPopover({ source: trigger.value });
  else panel.value.showModal();
  positionAndFocus();
}

function deletePresentation() {
  close();
  emit("remove", trigger.value);
}

onBeforeUnmount(stopTracking);
</script>

<template>
  <button :id="id + '-trigger'" ref="trigger" class="presentation-actions-trigger" type="button" :data-presentation-actions="deck.id"
    :aria-label="'Действия с презентацией «' + deck.title + '»'" title="Действия с презентацией"
    aria-haspopup="menu" :aria-expanded="expanded" :aria-controls="id" :popovertarget="nativePopover ? id : undefined"
    @click.prevent="toggleMenu" @keydown.down.prevent="!expanded && toggleMenu()" @keydown.up.prevent="!expanded && toggleMenu()">
    <Icon name="more" />
  </button>
  <component :is="nativePopover ? 'div' : 'dialog'" :id="id" ref="panel" class="presentation-actions-menu"
    :aria-labelledby="nativePopover ? undefined : id + '-trigger'"
    :popover="nativePopover ? 'auto' : undefined" @toggle="onToggle" @cancel.prevent="close()"
    v-on="dialogBackdrop" @keydown.esc.stop.prevent="close()" @keydown.tab="close()">
    <div role="menu" :aria-labelledby="id + '-trigger'">
      <button ref="item" type="button" role="menuitem" tabindex="-1" aria-haspopup="dialog"
        @click="deletePresentation"><Icon name="trash" />Удалить презентацию</button>
    </div>
  </component>
</template>

<style scoped>
.presentation-actions-trigger {
  display: grid; place-items: center; flex: none; width: 2rem; height: 2rem; padding: 0;
  border: 0; border-radius: 100vmax; background: transparent; color: var(--secondary);
}
.presentation-actions-trigger:hover, .presentation-actions-trigger[aria-expanded="true"] { color: var(--accent); background: var(--control-hover); }
.presentation-actions-trigger:focus-visible { outline-offset: -2px; }
.presentation-actions-trigger .icon { width: 1.15rem; height: 1.15rem; }
.presentation-actions-menu {
  position: fixed; inset: auto; margin: 0; padding: .25rem;
  max-width: calc(100vw - 1rem); max-height: calc(100dvh - 1rem); overflow: auto;
  border: 1px solid var(--control-border); border-radius: 1rem;
  color: var(--ink); background: var(--surface); box-shadow: var(--glass-shadow);
}
.presentation-actions-menu::backdrop { background: transparent; }
.presentation-actions-menu button { display: flex; align-items: center; gap: .55rem;
  min-height: 2.75rem; padding: .45rem .8rem; border: 0; border-radius: .75rem; color: var(--error);
  background: transparent; font: inherit; text-align: start; line-height: 1.25; }
.presentation-actions-menu button:hover, .presentation-actions-menu button:focus-visible { background: var(--control-hover); }
.presentation-actions-menu button:focus-visible { outline-offset: -2px; }
.presentation-actions-menu .icon { flex: none; width: 1rem; height: 1rem; }
@media (pointer: coarse) { .presentation-actions-trigger { min-width: 44px; min-height: 44px; } }
@media (forced-colors: active) { .presentation-actions-menu { border-color: ButtonText; } }
</style>
