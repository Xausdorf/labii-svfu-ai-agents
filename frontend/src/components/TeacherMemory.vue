<script setup>
import { nextTick, onMounted, ref } from "vue";
import Icon from "./Icon.vue";

const props = defineProps({
  owner: { type: String, required: true },
  subjects: { type: Array, required: true },
  post: { type: Function, required: true },
});
const memories = ref([]);
const ready = ref(false), busy = ref(false), editing = ref(false);
const text = ref(""), subjectId = ref(""), error = ref(""), status = ref("");
const addButton = ref(null), input = ref(null), list = ref(null);

async function load() {
  if (busy.value) return;
  busy.value = true;
  error.value = "";
  try {
    const result = await props.post("/api/memory/list", {}, props.owner);
    memories.value = result.memories;
    ready.value = true;
  } catch (cause) { error.value = cause.message; }
  finally { busy.value = false; }
}
onMounted(load);

async function edit(open) {
  editing.value = open;
  text.value = "";
  subjectId.value = "";
  error.value = "";
  status.value = "";
  await nextTick();
  (open ? input.value : addButton.value)?.focus();
}

async function save() {
  const note = text.value.trim();
  if (busy.value || !note || note.length > 240) return;
  busy.value = true;
  error.value = "";
  try {
    const { memory } = await props.post("/api/memory/save", { text: note, subjectId: subjectId.value || null }, props.owner);
    memories.value = [memory, ...memories.value.filter(item => item.id !== memory.id)];
  } catch (cause) {
    error.value = cause.message;
    return;
  }
  finally { busy.value = false; }
  await edit(false);
  status.value = "Заметка сохранена.";
}

async function remove(id) {
  if (busy.value) return;
  const index = memories.value.findIndex(item => item.id === id);
  busy.value = true;
  error.value = "";
  status.value = "";
  try {
    await props.post("/api/memory/delete", { id }, props.owner);
    memories.value = memories.value.filter(item => item.id !== id);
    status.value = "Заметка удалена.";
  } catch (cause) { error.value = cause.message; }
  finally { busy.value = false; }
  await nextTick();
  const buttons = list.value?.querySelectorAll("button");
  (buttons?.[index] || buttons?.[index - 1] || addButton.value)?.focus();
}
</script>

<template>
  <section class="teacher-memory" aria-labelledby="memory-heading">
    <div class="memory-heading">
      <h2 id="memory-heading">Память ассистента</h2>
      <button v-if="ready && !editing" ref="addButton" type="button" class="memory-add" :disabled="busy" @click="edit(true)">
        <Icon name="plus" />Добавить
      </button>
    </div>
    <p class="memory-description">Напишите в чате «Запомни: …» или добавьте заметку здесь. Ассистент учтёт её в ответах и презентациях.</p>
    <form v-if="editing" class="memory-form" @submit.prevent="save">
      <label>Что запомнить
        <textarea ref="input" v-model="text" rows="2" maxlength="240" required :disabled="busy"
          placeholder="Например, приводить примеры на Python" />
      </label>
      <label>Где учитывать
        <select v-model="subjectId" :disabled="busy">
          <option value="">Во всех чатах</option>
          <option v-for="subject in subjects" :key="subject.id" :value="subject.id">{{ subject.name }}</option>
        </select>
      </label>
      <div class="memory-actions">
        <button class="memory-save" type="submit" :disabled="busy || !text.trim()">{{ busy ? "Сохраняем…" : "Сохранить заметку" }}</button>
        <button class="memory-cancel" type="button" :disabled="busy" @click="edit(false)">Отмена</button>
      </div>
    </form>
    <p v-if="!ready && busy" class="memory-state" role="status">Загружаем заметки…</p>
    <p v-if="error" class="memory-error" role="alert">{{ error }}
      <button v-if="!ready" type="button" class="memory-cancel" @click="load">Повторить</button>
    </p>
    <ul v-if="memories.length" ref="list" class="memory-list" aria-label="Сохранённые заметки">
      <li v-for="memory in memories" :key="memory.id">
        <div>
          <small>{{ memory.subjectId ? subjects.find(s => s.id === memory.subjectId)?.name || "Предмет" : "Все чаты" }}</small>
          <p>{{ memory.text }}</p>
        </div>
        <button type="button" class="memory-delete" :disabled="busy || editing" :aria-label="'Удалить заметку «' + memory.text + '»'" title="Удалить заметку" @click="remove(memory.id)">
          <Icon name="trash" />
        </button>
      </li>
    </ul>
    <p v-else-if="ready && !editing" class="memory-state">Сохранённых заметок пока нет.</p>
    <span role="status" class="sr-only">{{ status }}</span>
  </section>
</template>

<style scoped>
.teacher-memory { margin-block-start: 1.6rem; border-top: 1px solid var(--stroke); padding-block-start: 1.35rem; }
.memory-heading, .memory-actions, .memory-list li { display: flex; align-items: center; gap: .6rem; }
.memory-heading, .memory-list li { justify-content: space-between; }
.memory-heading { flex-wrap: wrap; }
.memory-heading h2 { margin: 0; font-size: 1.18rem; line-height: 1.3; font-weight: 620; }
.teacher-memory button { min-height: 2.75rem; border: 1px solid transparent; border-radius: var(--control-radius); font: inherit; }
.memory-add, .memory-delete, .memory-cancel { display: inline-flex; align-items: center; justify-content: center; gap: .3rem; color: var(--secondary); background: transparent; }
.memory-add, .memory-cancel { padding: .35rem .5rem; }
.memory-heading .memory-add { background: var(--control-surface); color: var(--ink); border-color: var(--control-border); }
.teacher-memory .icon { inline-size: 1rem; block-size: 1rem; }
.memory-delete { min-width: 2.75rem; flex: none; }
.teacher-memory :is(.memory-add, .memory-delete, .memory-cancel):hover:enabled { color: var(--ink); background: var(--control-hover); }
.teacher-memory .memory-delete:hover:enabled { color: var(--error); }
.teacher-memory button:disabled { cursor: default; color: var(--disabled-ink); }
.memory-description, .memory-state, .memory-error { margin: .4rem 0 0; color: var(--secondary); line-height: 1.45; overflow-wrap: anywhere; }
.memory-state, .memory-error { margin-top: 1rem; }
.memory-error { color: var(--error); }
.memory-form { display: grid; gap: .8rem; margin-top: 1rem; }
.memory-form label { display: grid; gap: .35rem; color: var(--secondary); font-weight: 570; }
.memory-form textarea, .memory-form select {
  min-width: 0; width: 100%; min-height: 2.75rem; padding: .55rem .75rem; border: 1px solid var(--control-border);
  border-radius: var(--control-radius); color: var(--ink); background: var(--control-surface); font: inherit; font-weight: 400;
}
.memory-form textarea { resize: vertical; }
.memory-form textarea::placeholder { color: var(--secondary); opacity: 1; }
.memory-form option { background: var(--surface); color: var(--ink); }
.memory-actions { flex-wrap: wrap; }
.memory-save { padding: .5rem 1rem; background: var(--accent); color: var(--on-accent); }
.memory-save:hover:enabled { background: var(--button-hover); }
.memory-save:disabled { background: var(--disabled-fill); }
.memory-list { list-style: none; padding: 0; margin: .9rem 0 0; }
.memory-list li { padding-block: .65rem; align-items: start; }
.memory-list li + li { border-top: 1px solid var(--stroke); }
.memory-list li:last-child { padding-bottom: 0; }
.memory-list li div { min-width: 0; overflow-wrap: anywhere; }
.memory-list small { display: block; margin-bottom: .12rem; font-size: .85rem; color: var(--secondary); }
.memory-list p { margin: 0; line-height: 1.45; white-space: pre-line; }
@media (forced-colors: active) { .teacher-memory button { border-color: ButtonText; } }
</style>
