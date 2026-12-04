<script setup>
import { computed, onMounted, ref } from "vue";
import { dialogBackdrop } from "../dialog-backdrop.js";
import Icon from "./Icon.vue";

const props = defineProps({
  mode: { type: String, required: true },
  subjects: { type: Array, required: true },
  chats: { type: Array, required: true },
  showMaterials: Boolean,
  showHomework: Boolean,
});
const emit = defineEmits(["close", "open-subject", "open-chat", "open-materials", "open-homework"]);
const dialog = ref(null);
const input = ref(null);
const list = ref(null);
const query = ref("");
const directory = computed(() => props.mode === "subjects");
const title = computed(() => directory.value ? "Все предметы" : "Найти чат");
const subjectNames = computed(() => new Map(props.subjects.map(s => [s.id, s.name])));
const entries = computed(() => {
  if (directory.value) return props.subjects.map(s => ({ id: s.id, title: s.name }));
  return props.chats.map(chat => {
    const subject = chat.subjectId == null ? "Общие чаты" : subjectNames.value.get(chat.subjectId) || "Предмет недоступен";
    return { id: chat.id, title: chat.title || "Новый чат",
      context: chat.type === "presentation" ? `Презентация · ${subject}` : subject };
  });
});
function normalize(value) {
  return value.normalize("NFKC").toLocaleLowerCase("ru").replace(/ё/gu, "е").replace(/\p{Dash_Punctuation}/gu, "-");
}
const matches = computed(() => {
  const words = normalize(query.value).trim().split(/\s+/u).filter(Boolean);
  if (!words.length) return entries.value;
  return entries.value.filter(entry => {
    const haystack = normalize([entry.title, entry.context].filter(Boolean).join(" "));
    return words.every(word => haystack.includes(word));
  });
});

onMounted(() => {
  dialog.value.showModal();
  input.value.focus();
});
function finish(action, ...args) {
  dialog.value.close();
  emit(action, ...args);
}
function choose(id) {
  finish(directory.value ? "open-subject" : "open-chat", id);
}
function moveFocus(event, step) {
  const buttons = Array.from(list.value?.querySelectorAll("button") || []);
  if (!buttons.length) return;
  const index = buttons.indexOf(event.target);
  const next = index + step;
  if (next < 0) input.value.focus();
  else buttons[Math.min(next, buttons.length - 1)].focus();
}
</script>

<template>
  <dialog ref="dialog" class="navigation-dialog glass-surface" aria-labelledby="sidebar-navigation-title"
    v-on="dialogBackdrop" @cancel.prevent="finish('close')">
    <header>
      <h2 id="sidebar-navigation-title">{{ title }}</h2>
      <button type="button" class="close" aria-label="Закрыть" @click="finish('close')"><Icon name="close" /></button>
    </header>
    <input id="sidebar-navigation-query" ref="input" type="text" role="searchbox" autocomplete="off"
      :aria-label="directory ? 'Поиск по названию предмета' : 'Поиск по названию чата или предмета'"
      :placeholder="directory ? 'Название предмета' : 'Название чата или предмета'" :value="query"
      @input="query = $event.target.value" @keydown.down.prevent="moveFocus($event, 1)"
      @keydown.enter.prevent="!$event.isComposing && matches.length && choose(matches[0].id)" />
    <ul v-if="matches.length" ref="list" :aria-label="directory ? 'Предметы' : 'Найденные чаты'"
      @keydown.down.prevent="moveFocus($event, 1)" @keydown.up.prevent="moveFocus($event, -1)">
      <li v-for="entry in matches" :key="entry.id">
        <button type="button" :data-navigation-result="entry.id" @click="choose(entry.id)">
          <Icon v-if="directory" name="folder" /><span>{{ entry.title }}<small v-if="entry.context">{{ entry.context }}</small></span>
        </button>
      </li>
    </ul>
    <p role="status" :class="{ 'sr-only': matches.length }">
      <template v-if="matches.length">{{ query.trim() ? "Найдено: " + matches.length : "" }}</template>
      <template v-else>{{ query.trim() ? "Ничего не найдено." : directory ? "Пока нет предметов." : "Пока нет чатов." }}</template>
    </p>
    <nav v-if="directory && (showMaterials || showHomework)" aria-label="По всем предметам">
      <button v-if="showMaterials" type="button" @click="finish('open-materials')"><Icon name="book" />Все материалы</button>
      <button v-if="showHomework" type="button" @click="finish('open-homework')"><Icon name="file" />Все задания</button>
    </nav>
  </dialog>
</template>

<style scoped>
.navigation-dialog {
  width: min(28rem, calc(100% - 1.5rem)); max-height: min(36rem, calc(100dvh - 2rem));
  padding: clamp(.85rem, 3vw, 1.3rem); color: var(--ink); border-radius: var(--panel-radius);
}
.navigation-dialog[open] { display: flex; flex-direction: column; gap: .75rem; }
.navigation-dialog::backdrop { background: var(--scrim); }
header { display: flex; align-items: center; justify-content: space-between; gap: .5rem; }
h2 { margin: 0; font-size: 1.4rem; line-height: 1.2; font-weight: 620; }
button { border: 0; border-radius: var(--control-radius); background: transparent; color: var(--ink); font: inherit; }
button:hover { background: var(--control-hover); }
.close { display: grid; place-items: center; width: 2.75rem; height: 2.75rem; }
input {
  flex: none; width: 100%; min-height: 2.75rem; padding: .5rem .75rem; font: inherit; color: var(--ink);
  background: var(--control-surface); border: 1px solid var(--control-border); border-radius: var(--control-radius);
}
input::placeholder { color: var(--secondary); opacity: 1; }
ul { min-height: 0; overflow-y: auto; overscroll-behavior: contain; list-style: none; margin: 0; padding: 0; }
li button, nav button { display: flex; align-items: center; gap: .7rem; min-height: 2.75rem; text-align: start; padding: .55rem .65rem; }
li button { width: 100%; }
li button:focus-visible { outline-offset: -2px; }
li .icon, nav .icon { flex: none; width: 1.1rem; height: 1.1rem; color: var(--secondary); }
li span { min-width: 0; overflow-wrap: anywhere; line-height: 1.35; }
small { display: block; margin-top: .13rem; font-size: .85rem; color: var(--secondary); }
p { color: var(--secondary); margin: .2rem .1rem; }
nav { display: flex; flex-wrap: wrap; gap: .15rem; padding-top: .3rem; border-top: 1px solid var(--glass-divider); }
nav button { color: var(--secondary); font-size: .9rem; }
</style>
