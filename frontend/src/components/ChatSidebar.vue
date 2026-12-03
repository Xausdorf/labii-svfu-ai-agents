<script setup>
import { computed, nextTick, ref, watch } from "vue";
import CalendarShortcut from "./CalendarShortcut.vue";
import HistoryChatList from "./HistoryChatList.vue";
import Icon from "./Icon.vue";

const props = defineProps({
  chats: { type: Array, required: true },
  subjects: { type: Array, default: () => [] },
  activeId: String,
  activeSubjectId: String,
  displayName: { type: String, default: "" },
  calendarToday: { type: String, default: "" },
  calendarNow: { type: String, default: "" },
  calendarLessons: { type: Array, default: () => [] },
  calendarLoading: Boolean,
  calendarError: { type: String, default: "" },
  moveError: { type: String, default: "" },
  isAccount: Boolean,
  isHomework: Boolean,
  isMaterials: Boolean,
  showMaterials: Boolean,
  showHomework: Boolean,
  collapsed: Boolean,
  mobile: Boolean,
});
const emit = defineEmits(["new-chat", "open-chat", "open-subject", "delete-chat", "move-chat", "drop-chat", "dismiss-move-error", "rename-chat", "create-subject", "rename-subject", "open-calendar", "retry-calendar", "account", "toggle", "open-homework", "open-materials"]);
const actionsId = ref(null);
const dragType = "application/x-teaching-assistant-chat";
const dragId = ref(null);
// null identifies the general history. undefined means no drop target.
const dropTarget = ref(undefined);
const draggedChat = computed(() => dragId.value ? props.chats.find(chat => chat.id === dragId.value) : null);

function resetDrag() {
  dragId.value = null;
  dropTarget.value = undefined;
}
function startDrag(id, event) {
  resetDrag();
  if (props.collapsed || !props.subjects.length || !event.dataTransfer) {
    event.preventDefault();
    return;
  }
  event.dataTransfer.setData(dragType, id);
  event.dataTransfer.effectAllowed = "move";
  actionsId.value = null;
  dragId.value = id;
}
function canDrop(subjectId, transfer) {
  return !props.collapsed && draggedChat.value && (draggedChat.value.subjectId ?? null) !== subjectId
    && Array.from(transfer?.types ?? []).includes(dragType);
}
function hoverTarget(subjectId, event) {
  if (!canDrop(subjectId, event.dataTransfer)) {
    dropTarget.value = undefined;
    return;
  }
  event.preventDefault();
  event.dataTransfer.dropEffect = "move";
  dropTarget.value = subjectId;
}
function leaveTarget(subjectId, event) {
  if (dropTarget.value === subjectId && !event.currentTarget.contains(event.relatedTarget)) dropTarget.value = undefined;
}
function dropChat(subjectId, event) {
  const id = dragId.value;
  const accepted = canDrop(subjectId, event.dataTransfer) && event.dataTransfer.getData(dragType) === id;
  resetDrag();
  if (!accepted) return;
  event.preventDefault();
  openSubject(subjectId);
  emit("drop-chat", id, subjectId);
}

const rowActions = {
  "show-actions": id => { actionsId.value = id; },
  "open-chat": id => { actionsId.value = null; emit("open-chat", id); },
  "rename-chat": id => emit("rename-chat", id),
  "move-chat": id => emit("move-chat", id),
  "delete-chat": id => emit("delete-chat", id),
  "drag-chat": startDrag,
  "end-drag": resetDrag,
};
const selectedChat = computed(() => props.isAccount || props.isHomework || props.isMaterials ? undefined : props.activeId);
const subjectHeading = ref(null);
const expanded = ref(new Set());
const currentSubject = computed(() => props.activeSubjectId ?? props.chats.find(chat => chat.id === props.activeId)?.subjectId);
function openSubject(id) { if (id) expanded.value.add(id); }
function toggleSubject(id) {
  if (expanded.value.has(id)) expanded.value.delete(id);
  else openSubject(id);
}
function renameSubject(id, event) {
  event.currentTarget.focus({ preventScroll: true });
  emit("rename-subject", id);
}
async function revealSubjects() {
  emit("toggle");
  await nextTick();
  if (!props.collapsed) subjectHeading.value?.focus();
}
watch([currentSubject, () => props.activeId], ([id], [previous]) => {
  if (previous && id && previous !== id) expanded.value.delete(previous);
  openSubject(id);
}, { immediate: true });
watch(() => props.collapsed, () => { actionsId.value = null; resetDrag(); });

const subjectChats = computed(() => {
  const result = new Map();
  for (const chat of props.chats) {
    if (chat.subjectId == null) continue;
    if (!result.has(chat.subjectId)) result.set(chat.subjectId, []);
    result.get(chat.subjectId).push(chat);
  }
  return result;
});

const toggleLabel = computed(() => {
  if (props.mobile) return "Закрыть боковую панель";
  return props.collapsed ? "Развернуть историю чатов" : "Свернуть боковую панель";
});
const groups = computed(() => {
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  const yesterday = new Date(today);
  yesterday.setDate(today.getDate() - 1);
  const result = new Map();
  for (const chat of props.chats) {
    if (chat.subjectId != null) continue;
    const date = new Date(chat.updatedAt);
    const label = date >= today ? "Сегодня" : date >= yesterday ? "Вчера" : "Ранее";
    if (!result.has(label)) result.set(label, []);
    result.get(label).push(chat);
  }
  return [...result];
});
</script>

<template>
  <aside class="chat-sidebar glass-surface" :class="{ 'is-collapsed': collapsed }" aria-label="Боковая панель" @keydown.esc="resetDrag">
    <div class="sidebar-tools">
      <header class="sidebar-head">
        <button class="sidebar-icon sidebar-toggle" type="button" data-sidebar-toggle data-close-sidebar
          :aria-expanded="!collapsed" aria-controls="sidebar-history" :aria-label="toggleLabel" :title="toggleLabel"
          @click="$emit('toggle')"><Icon :name="mobile ? 'close' : 'panel'" /></button>
        <h2 class="rail-label" :aria-hidden="collapsed">Чаты</h2>
      </header>
      <div class="sidebar-compose">
        <button class="sidebar-row new-chat" type="button" aria-label="Новый чат"
          :title="collapsed ? 'Новый чат' : undefined" @click="$emit('new-chat')">
          <span class="sidebar-icon"><Icon name="compose" /></span>
          <span class="rail-label">Новый чат</span>
        </button>
        <button v-if="collapsed" class="sidebar-row subjects-jump" type="button" data-subjects-shortcut
          aria-label="Предметы" title="Предметы" aria-controls="sidebar-subjects" @click="revealSubjects">
          <span class="sidebar-icon"><Icon name="folder" /></span>
        </button>
      </div>
    </div>

    <button v-if="showHomework" class="sidebar-row workspace-link homework-link" type="button" aria-label="Задания и объявления"
      :aria-current="isHomework ? 'page' : undefined" :title="collapsed ? 'Задания и объявления' : undefined" @click="emit('open-homework')">
      <span class="sidebar-icon"><Icon name="file" /></span>
      <span class="rail-label">Задания и объявления</span>
    </button>

    <button v-if="showMaterials" class="sidebar-row workspace-link" type="button" aria-label="Материалы курса"
      :aria-current="isMaterials ? 'page' : undefined" :title="collapsed ? 'Материалы курса' : undefined" @click="emit('open-materials')">
      <span class="sidebar-icon"><Icon name="book" /></span>
      <span class="rail-label">Материалы курса</span>
    </button>

    <div v-if="moveError && !collapsed" class="move-error" role="alert">
      <span>{{ moveError }}</span>
      <button type="button" aria-label="Закрыть сообщение" @click="$emit('dismiss-move-error')"><Icon name="close" /></button>
    </div>
    <nav id="sidebar-history" class="sidebar-history" aria-label="Предметы и история чатов"
      :aria-hidden="collapsed || undefined" :inert="collapsed">
      <section id="sidebar-subjects" aria-labelledby="subjects-heading">
        <div class="section-heading">
          <h3 id="subjects-heading" ref="subjectHeading" tabindex="-1">Предметы</h3>
          <button v-if="!collapsed" type="button" class="create-subject" data-create-subject
            aria-label="Создать предмет" title="Создать предмет" @click="$emit('create-subject')">
            <Icon name="plus" />
          </button>
        </div>
        <ul class="subject-list">
          <li v-for="subject in subjects" :key="subject.id" :data-drop-subject="subject.id"
            :class="{ 'is-drop-target': dropTarget === subject.id }"
            @dragenter="hoverTarget(subject.id, $event)" @dragover="hoverTarget(subject.id, $event)"
            @dragleave="leaveTarget(subject.id, $event)" @drop="dropChat(subject.id, $event)">
            <div class="subject-row">
              <button type="button" class="subject-open" :class="{ selected: currentSubject === subject.id && !isAccount }"
                :title="subject.name" :data-open-subject="subject.id" :aria-current="currentSubject === subject.id && !isAccount ? 'location' : undefined"
                @click="openSubject(subject.id); emit('open-subject', subject.id)">
                <Icon name="folder" /><span>{{ subject.name }}</span>
              </button>
              <button type="button" class="subject-toggle" :data-subject-toggle="subject.id" :aria-expanded="expanded.has(subject.id)"
                :aria-controls="'subject-' + subject.id" :aria-label="'Чаты предмета «' + subject.name + '»'" @click="toggleSubject(subject.id)">
                <i class="disclosure" aria-hidden="true"></i>
              </button>
              <button v-if="!collapsed" type="button" class="rename-subject" :data-rename-subject="subject.id"
                :aria-label="'Переименовать предмет «' + subject.name + '»'" title="Переименовать предмет"
                @click="renameSubject(subject.id, $event)"><Icon name="pencil" /></button>
            </div>
            <div :id="'subject-' + subject.id" :hidden="!expanded.has(subject.id)" class="subject-content">
              <template v-if="expanded.has(subject.id)">
                <button type="button" class="subject-new-chat" :data-new-subject-chat="subject.id"
                  :aria-label="'Новый чат в предмете «' + subject.name + '»'" @click="$emit('new-chat', subject.id)">
                  <Icon name="plus" />Новый чат
                </button>
                <HistoryChatList v-if="subjectChats.has(subject.id)" class="subject-chats" :chats="subjectChats.get(subject.id)"
                  :active-id="selectedChat" :actions-id="actionsId" :collapsed="collapsed" can-move v-on="rowActions" />
              </template>
            </div>
          </li>
        </ul>
      </section>
      <section class="general-history" aria-label="История чатов" data-drop-history
        :class="{ 'is-drop-target': dropTarget === null }"
        @dragenter="hoverTarget(null, $event)" @dragover="hoverTarget(null, $event)"
        @dragleave="leaveTarget(null, $event)" @drop="dropChat(null, $event)">
        <div class="section-heading"><h3>История чатов</h3></div>
        <div class="general-chat-list">
          <section v-for="[label, entries] in groups" :key="label" class="history-group">
            <h4>{{ label }}</h4>
            <HistoryChatList :chats="entries" :active-id="selectedChat" :actions-id="actionsId" :collapsed="collapsed"
              :can-move="subjects.length > 0" v-on="rowActions" />
          </section>
          <p v-if="!groups.length" class="empty-history">Здесь появятся чаты без предмета.</p>
        </div>
      </section>
    </nav>

    <footer class="sidebar-footer">
      <CalendarShortcut :today="calendarToday" :now="calendarNow" :lessons="calendarLessons" :collapsed="collapsed"
        :loading="calendarLoading" :error="calendarError" @retry="$emit('retry-calendar')" @open="$emit('open-calendar')" />
      <button class="sidebar-row account-link" type="button" :aria-current="isAccount ? 'page' : undefined"
        :aria-label="displayName ? 'Личный кабинет, ' + displayName : 'Личный кабинет'"
        :title="displayName ? 'Личный кабинет, ' + displayName : 'Личный кабинет'" @click="$emit('account')">
        <span class="sidebar-icon">
          <span class="account-avatar" aria-hidden="true">
            <template v-if="displayName?.trim()">{{ displayName.trim().charAt(0).toLocaleUpperCase("ru") }}</template>
            <Icon v-else name="person" />
          </span>
        </span>
        <span class="rail-label account-label">
          <strong v-if="displayName">{{ displayName }}</strong><span>Личный кабинет</span>
        </span>
        <span class="rail-label short-account-label">Кабинет</span>
      </button>
    </footer>
  </aside>
</template>

<style scoped>
.chat-sidebar {
  --nav-gutter: .5rem;
  --icon-target: max(44px, 2.75rem);
  display: flex; flex-direction: column; min-width: 0; height: 100%; overflow: hidden;
  padding: .5rem var(--nav-gutter); border-radius: var(--panel-radius); color: var(--ink);
}
.chat-sidebar.is-collapsed { --nav-gutter: .3125rem; }
.sidebar-tools { flex: none; }
.chat-sidebar button { font: inherit; color: inherit; border: 0; border-radius: var(--control-radius); background: transparent; }
.chat-sidebar button:hover { background: var(--control-hover); }
.chat-sidebar button:focus-visible { outline-offset: -2px; }
.chat-sidebar .icon { width: 1.23rem; height: 1.23rem; }
.sidebar-head, .sidebar-row { display: flex; align-items: center; width: 100%; min-width: 0; }
.sidebar-icon {
  flex: 0 0 var(--icon-target); inline-size: var(--icon-target); block-size: var(--icon-target);
  display: grid; place-items: center; padding: 0;
}
.sidebar-toggle { color: var(--secondary); }
.sidebar-head h2 { margin: 0; font-size: 1.13rem; line-height: 1.25; font-weight: 650; letter-spacing: -.035em; }
.rail-label { white-space: nowrap; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.sidebar-row { padding: 0; text-align: start; }
.sidebar-compose { margin-block: .55rem .9rem; }
.chat-sidebar .new-chat {
  border: 1px solid var(--glass-divider); border-radius: 100vmax; background: var(--user-fill);
  color: var(--accent); box-shadow: var(--control-light); font-weight: 580;
}
.chat-sidebar .new-chat:hover { background: var(--control-hover); border-color: var(--control-border); }
.chat-sidebar .workspace-link {
  flex: none; min-height: 2.75rem; margin-block-end: .25rem; border-radius: var(--control-radius);
}
.chat-sidebar .workspace-link[aria-current] { color: var(--accent); background: var(--user-fill); font-weight: 580; }
.sidebar-history {
  display: flex; flex-direction: column; gap: clamp(.3rem, 1.7dvh, 1rem);
  flex: 1; min-height: 0; overflow: clip;
}
#sidebar-subjects, .general-history, .subject-list, .subject-list > li, .subject-content:not([hidden]) {
  display: flex; flex-direction: column; min-height: 0;
}
#sidebar-subjects { max-height: 55%; }
.general-history { flex: 1; }
.section-heading, .subject-row, .subject-new-chat { flex: none; }
.subject-list, .general-chat-list, .subject-chats {
  min-height: 0; overflow: hidden auto; overscroll-behavior-y: contain;
  scrollbar-width: thin;
  scrollbar-color: var(--stroke) transparent;
}
:global([data-low-vision] .chat-sidebar :is(.subject-list, .general-chat-list, .subject-chats)) { scrollbar-width: auto; }
.subject-list > li { flex: none; }
/* A folder keeps its title, new-chat action and at least one chat reachable. */
.subject-list > li:has(.subject-chats) { flex: 0 1 auto; min-height: calc(3 * var(--icon-target)); }
.general-chat-list { flex: 1; }
.section-heading { display: flex; align-items: center; justify-content: space-between; min-height: 2rem; padding-inline-start: .8rem; }
.section-heading h3 { margin: 0; color: var(--secondary); font-size: .85rem; font-weight: 600; }
.section-heading .create-subject { display: grid; place-items: center; width: 2rem; height: 2rem; padding: 0; color: var(--secondary); }
.create-subject .icon, .subject-new-chat .icon { width: 1.05rem; height: 1.05rem; }
.subject-list { margin: 0; padding: 0; list-style: none; }
.is-drop-target {
  outline: 2px dashed var(--focus); outline-offset: -2px; border-radius: .6rem;
  background: color-mix(in srgb, var(--accent) 9%, transparent);
}
.move-error { display: flex; align-items: flex-start; gap: .3rem; margin: 0 0 .5rem; padding-inline-start: .65rem; color: var(--error); }
.move-error span { flex: 1; align-self: center; font-size: .9rem; overflow-wrap: anywhere; }
.move-error button { display: grid; flex: none; place-items: center; width: var(--icon-target); height: var(--icon-target); padding: 0; }
.move-error .icon { width: 1rem; height: 1rem; }
.subject-row { display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center; }
.subject-row .rename-subject {
  display: grid; place-items: center; width: 2rem; height: 2rem; padding: 0;
  opacity: 0; pointer-events: none; color: var(--secondary);
}
.rename-subject .icon { width: 1rem; height: 1rem; }
.subject-row:is(:hover, :focus-within) .rename-subject { opacity: 1; pointer-events: auto; }
.subject-open, .subject-new-chat {
  display: flex; align-items: center; gap: .55rem; width: 100%; min-height: 2.5rem; padding: .4rem .8rem; text-align: start;
}
.subject-open .icon { flex: none; width: 1.1rem; height: 1.1rem; color: var(--secondary); }
.subject-open span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.chat-sidebar .subject-open.selected { color: var(--accent); background: var(--user-fill); font-weight: 580; }
.subject-row .subject-toggle { display: grid; place-items: center; width: 2rem; min-height: 2.5rem; }
.disclosure { flex: none; width: .42rem; height: .42rem;
  border: solid var(--secondary); border-width: 1.5px 1.5px 0 0; transform: rotate(45deg); }
.subject-toggle[aria-expanded="true"] .disclosure { transform: rotate(135deg); }
.subject-content { margin-inline-start: 1.28rem; border-inline-start: 1px solid color-mix(in srgb, var(--stroke) 48%, transparent); padding-inline-start: .2rem; }
.chat-sidebar .subject-new-chat { min-height: 2.25rem; color: var(--secondary); font-size: .9rem; }
.history-group + .history-group { margin-top: .8rem; }
.history-group h4 { margin: .55rem .8rem .2rem; font-size: .78rem; font-weight: 500; color: var(--secondary); }
.chat-sidebar button[aria-current="page"] { background: var(--user-fill); font-weight: 580; }
.empty-history { margin: .3rem .8rem; color: var(--secondary); font-size: .9rem; }
.sidebar-footer { display: grid; gap: .875rem; padding-top: .5rem; margin-top: .5rem; border-top: 1px solid color-mix(in srgb, var(--stroke) 27%, transparent); }
.is-collapsed .sidebar-footer { gap: .25rem; }
.short-account-label { display: none; }
@media (max-height: 46rem) {
  .chat-sidebar:not(.is-collapsed) .sidebar-tools { display: flex; align-items: center; gap: .25rem; margin-bottom: .25rem; }
  .chat-sidebar:not(.is-collapsed) .sidebar-head { width: auto; }
  .chat-sidebar:not(.is-collapsed) .sidebar-head h2 { display: none; }
  .chat-sidebar:not(.is-collapsed) .sidebar-compose { flex: 1; margin: 0; }
  .sidebar-history { overflow: hidden auto; gap: .25rem; overscroll-behavior: contain; }
  #sidebar-subjects { flex: none; max-height: max(calc(var(--icon-target) + 2.4rem), 40%); }
  .general-history { flex: 1 0 calc(var(--icon-target) + 3.3rem); }
  .sidebar-footer { flex: none; gap: .25rem; margin-top: .25rem; padding-top: .25rem; }
}
@media (max-height: 27rem) {
  .chat-sidebar:not(.is-collapsed) .sidebar-footer { grid-template-columns: auto minmax(0, 1fr); align-items: center; }
  .chat-sidebar:not(.is-collapsed) .account-link { grid-area: 1 / 2; }
  .sidebar-footer :deep(.mini-retry) { grid-column: 1 / -1; margin: 0; }
  #sidebar-subjects { max-height: max(calc(var(--icon-target) + 2.4rem), 38%); }
  .general-history { flex-basis: calc(var(--icon-target) + 2.4rem); }
  .history-group h4 { position: absolute; width: 1px; height: 1px; margin: 0; clip-path: inset(50%); overflow: hidden; }
  .chat-sidebar:not(.is-collapsed) .account-label { display: none; }
  .chat-sidebar:not(.is-collapsed) .short-account-label { display: inline; }
}
.account-avatar {
  display: grid; place-items: center; width: 1.9rem; height: 1.9rem; border-radius: 50%;
  background: var(--user-fill); color: var(--ink); font-size: .98rem; font-weight: 600;
}
.account-avatar .icon { width: 1.1rem; height: 1.1rem; }
.account-label { line-height: 1.2; padding-inline-end: .45rem; }
.account-label strong, .account-label > span { display: block; text-overflow: ellipsis; overflow: hidden; }
.account-label strong { font-weight: 600; }
.account-label strong + span { margin-top: .12rem; font-size: .88rem; color: var(--secondary); }
.is-collapsed .rail-label, .is-collapsed .sidebar-history { visibility: hidden; opacity: 0; }
.is-collapsed .sidebar-history { overflow: hidden; }
@media (prefers-reduced-motion: no-preference) {
  .rail-label, .sidebar-history { transition: opacity 130ms ease-out 55ms, visibility 0s; }
  .is-collapsed .rail-label, .is-collapsed .sidebar-history { transition: opacity 90ms ease-out, visibility 0s 90ms; }
  .chat-sidebar button { transition: background-color 120ms ease-out; }
}
@media (hover: none), (any-pointer: coarse) {
  .subject-open, .subject-row .subject-toggle, .chat-sidebar .subject-new-chat { min-height: max(44px, 2.75rem); }
  .subject-row .subject-toggle { width: max(44px, 2.75rem); }
  .section-heading .create-subject, .subject-row .rename-subject { width: max(44px, 2.75rem); height: max(44px, 2.75rem); }
  .subject-row .rename-subject { opacity: 1; pointer-events: auto; }
}
@media (forced-colors: active) { .chat-sidebar button[aria-current="page"] { outline: 1px solid Highlight; outline-offset: -2px; } }
</style>
