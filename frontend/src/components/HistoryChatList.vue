<script setup>
import { nextTick } from "vue";
import Icon from "./Icon.vue";

const props = defineProps({
  chats: { type: Array, required: true },
  activeId: String,
  actionsId: String,
  collapsed: Boolean,
  canMove: Boolean,
});
const emit = defineEmits(["open-chat", "show-actions", "rename-chat", "move-chat", "delete-chat", "drag-chat", "end-drag"]);
let trigger;
const titleOf = chat => chat.title || "Новый чат";

async function toggleActions(id, event) {
  trigger = event.currentTarget;
  if (props.actionsId === id) { emit("show-actions", null); return; }
  emit("show-actions", id);
  await nextTick();
  if (props.actionsId !== id || props.collapsed) return;
  const panel = trigger.closest("li")?.querySelector("[data-chat-action-list]");
  panel?.scrollIntoView({ block: "nearest", inline: "nearest" });
  panel?.querySelector("[data-rename-chat]")?.focus();
}

function closeActions() {
  emit("show-actions", null);
  trigger?.focus({ preventScroll: true });
}
function choose(action, id) {
  closeActions();
  emit(action, id);
}
function onKey(id, event) {
  if (event.key !== "Escape" || props.actionsId !== id) return;
  event.stopPropagation();
  event.preventDefault();
  closeActions();
}
function leaveRow(id, event) {
  if (props.actionsId === id && !event.currentTarget.contains(event.relatedTarget)) emit("show-actions", null);
}
</script>

<template>
  <ul class="history-chats">
    <li v-for="chat in chats" :key="chat.id" class="history-entry"
      @keydown="onKey(chat.id, $event)" @focusout="leaveRow(chat.id, $event)">
      <div class="history-line">
        <button type="button" class="open-chat" data-opal-trail="chat" :aria-current="chat.id === activeId ? 'page' : undefined"
          :draggable="canMove && !collapsed" :data-drag-chat="canMove && !collapsed ? chat.id : undefined"
          @dragstart="$emit('drag-chat', chat.id, $event)" @dragend="$emit('end-drag')"
          :title="titleOf(chat)" :aria-label="chat.type === 'presentation' ? 'Презентация «' + titleOf(chat) + '»' : undefined"
          @click="$emit('open-chat', chat.id)"><Icon v-if="chat.type === 'presentation'" class="chat-kind" name="file" />{{ titleOf(chat) }}</button>
        <button v-if="!collapsed" type="button" class="row-action" :data-chat-actions="chat.id"
          :aria-expanded="actionsId === chat.id" :aria-controls="actionsId === chat.id ? 'actions-' + chat.id : undefined"
          :aria-label="'Действия с чатом «' + titleOf(chat) + '»'" title="Действия с чатом"
          @click="toggleActions(chat.id, $event)"><Icon name="more" /></button>
      </div>
      <div v-if="!collapsed && actionsId === chat.id" :id="'actions-' + chat.id" data-chat-action-list
        class="chat-actions" role="group" :aria-label="'Действия с чатом «' + titleOf(chat) + '»'">
        <button type="button" :data-rename-chat="chat.id" :aria-label="'Переименовать чат «' + titleOf(chat) + '»'"
          @click="choose('rename-chat', chat.id)">
          <Icon name="pencil" />Переименовать
        </button>
        <button v-if="canMove" type="button" :data-move-chat="chat.id" :aria-label="'Переместить чат «' + titleOf(chat) + '»'"
          @click="choose('move-chat', chat.id)">
          <Icon name="folder-move" />Переместить
        </button>
        <button type="button" class="delete-chat" :data-delete-chat="chat.id" :aria-label="'Удалить чат «' + titleOf(chat) + '»'"
          @click="choose('delete-chat', chat.id)">
          <Icon name="trash" />Удалить
        </button>
      </div>
    </li>
  </ul>
</template>

<style scoped>
.history-chats { margin: 0; padding: 0; list-style: none; }
.history-entry { --action-size: 2rem; }
.history-line { position: relative; }
.history-entry button { border: 0; border-radius: var(--control-radius); background: transparent; font: inherit; color: inherit; }
.history-entry button:hover { background: var(--control-hover); }
.open-chat[aria-current] { background: var(--user-fill); color: var(--accent); box-shadow: var(--control-light); }
.history-entry button:focus-visible { outline-offset: -2px; }
.history-entry .open-chat {
  display: block; width: 100%; min-height: 2.55rem; padding: .45rem .8rem; text-align: start;
  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; line-height: 1.35;
}
.open-chat[aria-current] { font-weight: 580; }
.open-chat .chat-kind { width: .95rem; height: .95rem; margin-inline-end: .4rem; vertical-align: -.1rem; color: var(--secondary); }
@media (hover: hover) and (pointer: fine) {
  .open-chat[draggable="true"] { cursor: grab; }
  .open-chat[draggable="true"]:active { cursor: grabbing; }
}
.history-entry:is(:hover, :focus-within) .open-chat { padding-inline-end: calc(var(--action-size) + .15rem); }
.history-entry .row-action {
  position: absolute; inset-block: 0; inset-inline-end: 0; margin-block: auto;
  display: grid; place-items: center; width: var(--action-size); height: var(--action-size);
  padding: 0; color: var(--secondary); opacity: 0; pointer-events: none;
}
.row-action .icon { width: 1.15rem; height: 1.15rem; }
.history-entry:is(:hover, :focus-within) .row-action { opacity: 1; pointer-events: auto; }
.chat-actions {
  display: grid; margin: .15rem .1rem .35rem .65rem; padding: .2rem; border: 1px solid var(--stroke);
  border-radius: .7rem; background: var(--surface);
}
.chat-actions button {
  display: flex; align-items: center; gap: .55rem; min-height: 2.2rem; padding: .3rem .55rem;
  text-align: start; font-size: .9rem; overflow-wrap: anywhere;
}
.chat-actions .icon { width: 1rem; height: 1rem; flex: none; color: var(--secondary); }
.history-entry .delete-chat:is(:hover, :focus-visible) { color: var(--error); }
@media (hover: none), (any-pointer: coarse) {
  .history-entry { --action-size: max(44px, 2.75rem); }
  .history-entry .open-chat { min-height: var(--action-size); padding-inline-end: calc(var(--action-size) + .15rem); }
  .chat-actions button { min-height: var(--action-size); }
  .history-entry .row-action { opacity: 1; pointer-events: auto; }
}
@media (forced-colors: active) {
  .open-chat[aria-current] { outline: 1px solid Highlight; outline-offset: -2px; }
}
</style>
