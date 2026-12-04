<script setup>
import { computed, ref, watch } from "vue";
import CalendarShortcut from "./CalendarShortcut.vue";
import HistoryChatList from "./HistoryChatList.vue";
import Icon from "./Icon.vue";
import SidebarNavigationDialog from "./SidebarNavigationDialog.vue";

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
const emit = defineEmits(["new-chat", "open-chat", "open-subject", "leave-subject", "delete-chat", "move-chat", "drop-chat", "dismiss-move-error", "rename-chat", "create-subject", "rename-subject", "open-calendar", "retry-calendar", "account", "toggle", "open-homework", "open-materials", "open-all-homework", "open-all-materials"]);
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
const picker = ref(null);
const subjectId = computed(() => props.activeSubjectId ?? props.chats.find(chat => chat.id === props.activeId)?.subjectId);
const subject = computed(() => props.subjects.find(item => item.id === subjectId.value));
const visibleChats = computed(() => props.chats.filter(chat => (chat.subjectId ?? null) === (subject.value?.id ?? null)));
const toggleLabel = computed(() => {
  if (props.mobile) return "Закрыть боковую панель";
  return props.collapsed ? "Развернуть историю чатов" : "Свернуть боковую панель";
});

function newChat() {
  if (subject.value) emit("new-chat", subject.value.id);
  else emit("new-chat");
}
function renameSubject(id, event) {
  event.currentTarget.focus({ preventScroll: true });
  emit("rename-subject", id);
}
function pickSubject(id) {
  picker.value = null;
  if (props.collapsed) emit("toggle");
  emit("open-subject", id);
}
function pickChat(id) {
  picker.value = null;
  emit("open-chat", id);
}
watch([subjectId, () => props.collapsed], () => { actionsId.value = null; resetDrag(); });
</script>

<template>
  <aside class="chat-sidebar glass-surface" :class="{ 'is-collapsed': collapsed }" aria-label="Боковая панель" @keydown.esc="resetDrag">
    <div class="sidebar-tools">
      <header class="sidebar-head">
        <button class="sidebar-icon sidebar-toggle" type="button" data-sidebar-toggle data-close-sidebar
          :aria-expanded="!collapsed" aria-controls="sidebar-history" :aria-label="toggleLabel" :title="toggleLabel"
          @click="$emit('toggle')"><Icon :name="mobile ? 'close' : 'panel'" /></button>
        <template v-if="!collapsed">
          <button v-if="subject" type="button" class="back-to-subjects" data-leave-subject
            @click="$emit('leave-subject')"><i class="back-arrow" aria-hidden="true"></i>Назад к списку</button>
          <template v-else>
            <h2>Чаты</h2>
            <button type="button" class="search-chats" data-search-chats aria-label="Найти чат" title="Найти чат"
              aria-haspopup="dialog" @click="picker = 'search'"><Icon name="search" /></button>
          </template>
        </template>
      </header>
      <div class="sidebar-compose">
        <button class="sidebar-row new-chat" type="button" :data-new-subject-chat="subject?.id"
          :aria-label="subject ? 'Новый чат в предмете «' + subject.name + '»' : 'Новый чат'"
          :title="collapsed ? (subject ? 'Новый чат в предмете «' + subject.name + '»' : 'Новый чат') : undefined"
          @click="newChat">
          <span class="sidebar-icon"><Icon name="compose" /></span>
          <span class="rail-label">Новый чат</span>
        </button>
        <button v-if="collapsed" class="sidebar-row subjects-jump" type="button" data-subjects-shortcut
          aria-label="Предметы" title="Предметы" aria-haspopup="dialog" @click="picker = 'subjects'">
          <span class="sidebar-icon"><Icon name="folder" /></span>
        </button>
      </div>
    </div>

    <nav v-if="subject && (showMaterials || showHomework)" class="subject-tools" aria-label="Разделы предмета">
      <button v-if="showMaterials" class="sidebar-row workspace-link" type="button" aria-label="Материалы курса"
        :aria-current="isMaterials ? 'page' : undefined" :title="collapsed ? 'Материалы курса' : undefined" @click="emit('open-materials')">
        <span class="sidebar-icon"><Icon name="book" /></span><span class="rail-label">Материалы</span>
      </button>
      <button v-if="showHomework" class="sidebar-row workspace-link homework-link" type="button" aria-label="Задания и объявления"
        :aria-current="isHomework ? 'page' : undefined" :title="collapsed ? 'Задания и объявления' : undefined" @click="emit('open-homework')">
        <span class="sidebar-icon"><Icon name="file" /></span><span class="rail-label">Задания</span>
      </button>
    </nav>

    <div v-if="moveError && !collapsed" class="move-error" role="alert">
      <span>{{ moveError }}</span>
      <button type="button" aria-label="Закрыть сообщение" @click="$emit('dismiss-move-error')"><Icon name="close" /></button>
    </div>
    <nav id="sidebar-history" class="sidebar-history" aria-label="Предметы и история чатов"
      :aria-hidden="collapsed || undefined" :inert="collapsed">
      <section v-if="!subject" id="sidebar-subjects" aria-labelledby="subjects-heading">
        <div class="section-heading">
          <h3 id="subjects-heading">Предметы</h3>
          <button v-if="!collapsed" class="all-subjects"
            type="button" data-all-subjects aria-label="Все предметы" aria-haspopup="dialog" @click="picker = 'subjects'">Все</button>
          <button v-if="!collapsed" type="button" class="create-subject" data-create-subject
            aria-label="Создать предмет" title="Создать предмет" @click="$emit('create-subject')"><Icon name="plus" /></button>
        </div>
        <ul class="subject-list">
          <li v-for="item in subjects.slice(0, 3)" :key="item.id" class="subject-row"
            :data-drop-subject="dragId ? undefined : item.id"
            :class="{ 'is-drop-target': dropTarget === item.id }"
            @dragenter="hoverTarget(item.id, $event)" @dragover="hoverTarget(item.id, $event)"
            @dragleave="leaveTarget(item.id, $event)" @drop="dropChat(item.id, $event)">
            <button type="button" class="subject-open" :title="item.name" :data-open-subject="item.id"
              @click="$emit('open-subject', item.id)">
              <Icon name="folder" /><span>{{ item.name }}</span><i class="disclosure" aria-hidden="true"></i>
            </button>
            <button v-if="!collapsed" type="button" class="rename-subject" :data-rename-subject="item.id"
              :aria-label="'Переименовать предмет «' + item.name + '»'" title="Переименовать предмет"
              @click="renameSubject(item.id, $event)"><Icon name="pencil" /></button>
          </li>
        </ul>
      </section>
      <section class="general-history" :aria-label="subject ? 'Чаты предмета' : 'История чатов'"
        :data-drop-history="!subject && !dragId ? '' : undefined"
        @dragenter="hoverTarget(subject?.id ?? null, $event)" @dragover="hoverTarget(subject?.id ?? null, $event)"
        @dragleave="leaveTarget(subject?.id ?? null, $event)" @drop="dropChat(subject?.id ?? null, $event)">
        <div class="section-heading">
          <h3 v-if="subject && mobile" class="drawer-subject"><span class="sr-only">Чаты предмета — </span>{{ subject.name }}</h3>
          <h3 v-else>{{ subject ? 'Чаты предмета' : 'Недавние чаты' }}</h3>
          <button v-if="subject && !collapsed" type="button" class="rename-subject" :data-rename-subject="subject.id"
            :aria-label="'Переименовать предмет «' + subject.name + '»'" title="Переименовать предмет"
            @click="renameSubject(subject.id, $event)"><Icon name="pencil" /></button>
        </div>
        <div :key="subject?.id ?? ''" class="general-chat-list">
          <HistoryChatList v-if="visibleChats.length" :chats="visibleChats" :active-id="selectedChat" :actions-id="actionsId"
            :collapsed="collapsed" :can-move="subjects.length > 0" v-on="rowActions" />
          <p v-else class="empty-history">{{ subject ? 'У предмета пока нет чатов.' : 'Здесь появятся чаты без предмета.' }}</p>
        </div>
      </section>

      <section v-if="draggedChat" class="drag-destinations" aria-label="Куда переместить чат">
        <h3>Переместить чат</h3>
        <ul>
          <li v-if="draggedChat.subjectId" data-drop-history :class="{ 'is-drop-target': dropTarget === null }"
            @dragenter="hoverTarget(null, $event)" @dragover="hoverTarget(null, $event)"
            @dragleave="leaveTarget(null, $event)" @drop="dropChat(null, $event)">
            <Icon name="folder-move" />Общие чаты
          </li>
          <li v-for="item in subjects.filter(item => item.id !== draggedChat.subjectId)" :key="item.id"
            :data-drop-subject="item.id" :class="{ 'is-drop-target': dropTarget === item.id }"
            @dragenter="hoverTarget(item.id, $event)" @dragover="hoverTarget(item.id, $event)"
            @dragleave="leaveTarget(item.id, $event)" @drop="dropChat(item.id, $event)">
            <Icon name="folder" /><span>{{ item.name }}</span>
          </li>
        </ul>
      </section>
    </nav>
    <SidebarNavigationDialog v-if="picker" :mode="picker" :subjects="subjects" :chats="chats"
      :show-materials="showMaterials" :show-homework="showHomework"
      @close="picker = null" @open-subject="pickSubject" @open-chat="pickChat"
      @open-materials="picker = null; emit('open-all-materials')" @open-homework="picker = null; emit('open-all-homework')" />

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
.sidebar-head h2 { flex: 1; margin: 0; font-size: 1.13rem; line-height: 1.25; font-weight: 650; letter-spacing: -.035em; }
.rail-label { white-space: nowrap; min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.sidebar-row { padding: 0; text-align: start; }
.sidebar-compose { margin-block: .55rem .9rem; }
.chat-sidebar .new-chat {
  border: 1px solid var(--glass-divider); border-radius: 100vmax; background: var(--user-fill);
  color: var(--accent); box-shadow: var(--control-light); font-weight: 580;
}
.chat-sidebar .new-chat:hover { background: var(--control-hover); border-color: var(--control-border); }
.chat-sidebar :is(.search-chats, .rename-subject, .create-subject) {
  flex: none; display: grid; place-items: center; padding: 0; color: var(--secondary); width: 2rem; height: 2rem;
}
.chat-sidebar .search-chats { width: var(--icon-target); height: var(--icon-target); }
.chat-sidebar .search-chats .icon { width: 1.05rem; }
.chat-sidebar .back-to-subjects {
  display: flex; align-items: center; gap: .55rem; min-height: var(--icon-target); padding: 0 .45rem;
  font-size: .92rem; color: var(--secondary); text-align: start;
}
.back-arrow, .disclosure { display: block; width: .43rem; height: .43rem; border: solid var(--secondary); border-width: 1.5px 1.5px 0 0; }
.back-arrow { transform: rotate(-135deg); }
.disclosure { margin-inline-start: auto; transform: rotate(45deg); }
.subject-tools { flex: none; margin-block-end: .7rem; }
.subject-tools .workspace-link { min-height: 2.5rem; }
.workspace-link .sidebar-icon { height: 2.5rem; }
.is-collapsed .workspace-link .sidebar-icon { height: var(--icon-target); }
.chat-sidebar .workspace-link[aria-current] { color: var(--accent); background: var(--user-fill); font-weight: 580; }
.sidebar-history { position: relative; display: flex; flex-direction: column; gap: .85rem; flex: 1; min-height: 0; overflow: clip; }
#sidebar-subjects { flex: none; }
.general-history { flex: 1; display: flex; flex-direction: column; min-height: 0; }
.general-chat-list { flex: 1; min-height: 0; overflow-y: auto; overscroll-behavior: contain; scrollbar-width: thin; scrollbar-color: var(--stroke) transparent; }
:global([data-low-vision] .chat-sidebar .general-chat-list) { scrollbar-width: auto; }
.section-heading { flex: none; display: flex; align-items: center; gap: .15rem; min-height: 2rem; padding-inline-start: .8rem; }
.section-heading h3, .drag-destinations h3 { margin: 0; color: var(--secondary); font-size: .85rem; font-weight: 600; }
.section-heading h3 { flex: 1; }
.section-heading .drawer-subject { min-width: 0; overflow-wrap: anywhere; }
.section-heading .all-subjects { padding: .3rem .5rem; min-height: 2rem; font-size: .82rem; color: var(--secondary); }
.create-subject .icon, .rename-subject .icon { width: 1rem; height: 1rem; }
.subject-list, .drag-destinations ul { margin: 0; padding: 0; list-style: none; }
.drag-destinations {
  position: absolute; z-index: 1; inset: 0; display: flex; flex-direction: column;
  padding: .45rem; border: 1px solid var(--glass-divider); border-radius: var(--control-radius); background: var(--surface);
}
.drag-destinations h3 { padding: .25rem .4rem .5rem; }
.drag-destinations ul { min-height: 0; overflow: auto; }
.drag-destinations li { display: flex; align-items: center; gap: .6rem; padding: .55rem; min-height: 2.5rem; overflow-wrap: anywhere; }
.drag-destinations .icon { width: 1rem; height: 1rem; flex: none; }
.is-drop-target {
  outline: 2px dashed var(--focus); outline-offset: -2px; border-radius: .6rem;
  background: color-mix(in srgb, var(--accent) 9%, transparent);
}
.move-error { display: flex; align-items: flex-start; gap: .3rem; margin: 0 0 .5rem; padding-inline-start: .65rem; color: var(--error); }
.move-error span { flex: 1; align-self: center; font-size: .9rem; overflow-wrap: anywhere; }
.move-error button { display: grid; flex: none; place-items: center; width: var(--icon-target); height: var(--icon-target); padding: 0; }
.move-error .icon { width: 1rem; height: 1rem; }
.subject-row { position: relative; }
.subject-row .rename-subject { position: absolute; inset-inline-end: 1.65rem; inset-block: 0; margin-block: auto; opacity: 0; pointer-events: none; }
.subject-row:is(:hover, :focus-within) .rename-subject { opacity: 1; pointer-events: auto; }
.subject-open { display: flex; align-items: center; gap: .55rem; width: 100%; min-height: 2.45rem; padding: .4rem .8rem; text-align: start; }
.subject-open .icon { flex: none; width: 1.1rem; height: 1.1rem; color: var(--secondary); }
.subject-open span { flex: 1; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.disclosure { flex: none; }
.subject-row:is(:hover, :focus-within) .disclosure { margin-inline-start: 2rem; }
.chat-sidebar button[aria-current="page"] { background: var(--user-fill); font-weight: 580; }
.empty-history { margin: .3rem .8rem; color: var(--secondary); font-size: .9rem; }
.sidebar-footer { flex: none; display: grid; gap: .875rem; padding-top: .5rem; margin-top: .5rem; border-top: 1px solid color-mix(in srgb, var(--stroke) 27%, transparent); }
.is-collapsed .sidebar-footer { gap: .25rem; }
.short-account-label { display: none; }
@media (max-height: 46rem) {
  .sidebar-history { gap: .3rem; }
  .sidebar-compose { margin-block: .2rem .4rem; }
  .subject-tools { margin-block-end: .25rem; }
  .sidebar-footer { flex: none; gap: .25rem; margin-top: .25rem; padding-top: .25rem; }
}
@media (max-height: 38rem) {
  .subject-row:nth-child(n+2) { display: none; }
}
@media (max-height: 27rem) {
  .chat-sidebar:not(.is-collapsed) .sidebar-footer { grid-template-columns: auto minmax(0, 1fr); align-items: center; }
  .chat-sidebar:not(.is-collapsed) .account-link { grid-area: 1 / 2; }
  .sidebar-footer :deep(.mini-retry) { grid-column: 1 / -1; margin: 0; }
  .subject-list { display: none; }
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
  .subject-open, .section-heading .all-subjects, .workspace-link .sidebar-icon { min-height: var(--icon-target); }
  .subject-row .disclosure, .subject-row:is(:hover, :focus-within) .disclosure { margin-inline-start: var(--icon-target); }
  .section-heading .create-subject, .chat-sidebar .rename-subject { width: var(--icon-target); height: var(--icon-target); }
  .subject-row .rename-subject { opacity: 1; pointer-events: auto; }
}
@media (forced-colors: active) { .chat-sidebar button[aria-current="page"] { outline: 1px solid Highlight; outline-offset: -2px; } }
</style>
