<script setup>
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import Icon from "./Icon.vue";

const props = defineProps({
  lesson: { type: Object, default: null },
  day: { type: String, required: true },
  startMinute: { type: Number, default: 540 },
  courses: { type: Array, default: () => [] },
  groups: { type: Array, default: () => [] },
  save: { type: Function, required: true },
  remove: Function,
});
const emit = defineEmits(["close", "saved"]);
const dialog = ref(null), titleInput = ref(null), backButton = ref(null), deleteButton = ref(null);
const busy = ref(false), stale = ref(false), confirmDelete = ref(false), error = ref("");
const minute = 60_000;
const zone = "+09:00";

// datetime-local always displays the supplied wall time, even outside Yakutsk.
const wallTime = ms => new Date(ms + 9 * 60 * minute).toISOString().slice(0, 16);
const asStamp = value => Date.parse(value + zone);
const defaultStart = Date.parse(props.day + "T00:00" + zone) + (props.startMinute ?? 540) * minute;
const lesson = props.lesson;
const initialStart = wallTime(lesson ? Date.parse(lesson.start) : defaultStart);
const initialEnd = wallTime(lesson ? Date.parse(lesson.end) : defaultStart + 90 * minute);
const draft = reactive({
  course: lesson?.course ?? "", group: lesson?.group ?? "", topic: lesson?.topic ?? "",
  kind: lesson?.kind ?? "", room: lesson?.room ?? "", start: initialStart, end: initialEnd,
});
const subjects = computed(() => [...new Set(props.courses.map(c => c.name).filter(Boolean))].sort());
const groupOptions = computed(() => [...new Set([...props.groups, ...props.courses.map(c => c.group)].filter(Boolean))].sort());
const start = computed(() => lesson && draft.start === initialStart ? lesson.start : draft.start + zone);
const end = computed(() => lesson && draft.end === initialEnd ? lesson.end : draft.end + zone);
const invalidRange = computed(() => draft.start && draft.end && Date.parse(end.value) <= Date.parse(start.value));
const canSave = computed(() => !busy.value && !stale.value && draft.course.trim() && draft.start && draft.end && !invalidRange.value);

onMounted(() => {
  dialog.value.showModal();
  titleInput.value.focus();
});

function close() {
  if (busy.value) return;
  dialog.value.close();
  emit("close");
}

function moveStart(value) {
  const duration = asStamp(draft.end) - asStamp(draft.start);
  draft.start = value;
  if (value && duration > 0) draft.end = wallTime(asStamp(value) + duration);
}

async function showRemoval(show) {
  if (busy.value || stale.value) return;
  confirmDelete.value = show;
  error.value = "";
  await nextTick();
  (show ? backButton.value : deleteButton.value)?.focus();
}

async function submit() {
  if (busy.value || stale.value || (!confirmDelete.value && !canSave.value)) return;
  error.value = "";
  busy.value = true;
  try {
    if (confirmDelete.value) {
      await props.remove();
    } else {
      await props.save({
        course: draft.course.trim(), group: draft.group.trim(), topic: draft.topic.trim(),
        kind: draft.kind.trim(), room: draft.room.trim(),
        start: start.value, end: end.value,
      });
    }
    if (dialog.value) {
      dialog.value.close();
      emit("saved", (confirmDelete.value ? initialStart : draft.start).slice(0, 10));
    }
  } catch (cause) {
    if (["calendar_conflict", "calendar_deleted", "lesson_unavailable"].includes(cause?.code)) {
      stale.value = true;
      error.value = cause.code === "calendar_conflict"
        ? "Занятие изменилось. Закройте редактор и откройте занятие заново."
        : "Занятие больше недоступно. Закройте редактор, чтобы вернуться к расписанию.";
    } else {
      error.value = cause?.message || "Не удалось сохранить изменения. Попробуйте ещё раз.";
    }
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <dialog ref="dialog" class="event-editor" lang="ru" aria-labelledby="event-editor-heading"
    @cancel.stop.prevent="confirmDelete && !stale ? showRemoval(false) : close()">
    <form :aria-busy="busy" @submit.prevent="submit">
      <header>
        <h2 id="event-editor-heading">{{ confirmDelete ? "Удалить занятие?" : lesson ? "Редактировать занятие" : "Новое занятие" }}</h2>
        <button type="button" class="close" aria-label="Закрыть редактор" :disabled="busy" @click="close"><Icon name="close" /></button>
      </header>

      <p v-if="confirmDelete" class="delete-question">«{{ lesson.course }}» исчезнет из вашего календаря.</p>
      <fieldset v-else class="fields" :disabled="busy">
        <label class="wide">Предмет или событие
          <input ref="titleInput" v-model="draft.course" type="text" list="event-subjects" required maxlength="200" autocomplete="off">
        </label>
        <datalist id="event-subjects"><option v-for="subject in subjects" :key="subject" :value="subject" /></datalist>

        <fieldset class="time-range wide">
          <legend>Время по Якутску</legend>
          <label>Начало<input type="datetime-local" required :value="draft.start" @change="moveStart($event.target.value)"></label>
          <label>Окончание<input v-model="draft.end" type="datetime-local" required :aria-invalid="invalidRange ? 'true' : undefined"
            :aria-describedby="invalidRange ? 'event-range-error' : undefined"></label>
          <p v-if="invalidRange" id="event-range-error" class="wide error" role="status">Окончание должно быть позже начала.</p>
        </fieldset>

        <label>Группа<input v-model="draft.group" type="text" list="event-groups" maxlength="80" autocomplete="off"></label>
        <datalist id="event-groups"><option v-for="group in groupOptions" :key="group" :value="group" /></datalist>
        <label>Аудитория<input v-model="draft.room" type="text" maxlength="120"></label>
        <details class="wide" :open="Boolean(lesson?.topic || lesson?.kind)">
          <summary>Тема и вид занятия</summary>
          <label>Тема<input v-model="draft.topic" type="text" maxlength="300"></label>
          <label>Вид занятия<input v-model="draft.kind" type="text" maxlength="100" list="event-kinds"></label>
          <datalist id="event-kinds">
            <option value="Лекция" /><option value="Практика" /><option value="Семинар" /><option value="Консультация" />
          </datalist>
        </details>
      </fieldset>

      <p v-if="!confirmDelete && lesson?.id?.startsWith('catalog:')" class="scope-note">Изменения увидите только вы.</p>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <footer>
        <template v-if="confirmDelete">
          <button ref="backButton" type="button" :disabled="busy" @click="stale ? close() : showRemoval(false)">{{ stale ? "Закрыть" : "Назад" }}</button>
          <button type="submit" class="danger" :disabled="busy || stale">{{ busy ? "Удаляем…" : "Удалить занятие" }}</button>
        </template>
        <template v-else>
          <button v-if="lesson && remove" ref="deleteButton" type="button" class="remove" :disabled="busy || stale" @click="showRemoval(true)">Удалить</button>
          <button type="submit" class="primary" :disabled="!canSave">
            {{ busy ? "Сохраняем…" : lesson ? "Сохранить" : "Создать занятие" }}
          </button>
        </template>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
.event-editor {
  width: min(31rem, calc(100% - 1.5rem)); max-width: none; max-height: calc(100dvh - 1.5rem);
  padding: 0; overflow: auto; overscroll-behavior: contain; color: var(--ink); background: var(--surface);
  border: 1px solid var(--glass-rim, var(--stroke)); border-radius: 1rem; box-shadow: 0 1rem 3rem rgb(0 0 0 / .14);
}
.event-editor::backdrop { background: rgb(0 0 0 / .35); }
form { padding: clamp(1rem, 4vw, 1.5rem); }
header, footer { display: flex; align-items: center; gap: .5rem; }
header { justify-content: space-between; margin-bottom: .9rem; }
h2 { margin: 0; font-size: 1.45rem; line-height: 1.17; font-weight: 620; letter-spacing: -.015em; }
fieldset { min-inline-size: 0; padding: 0; margin: 0; border: 0; }
.fields, .time-range { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: .8rem; row-gap: .9rem; }
.wide { grid-column: 1 / -1; }
label { display: grid; gap: .25rem; min-width: 0; color: var(--secondary); font-size: .94rem; font-weight: 540; }
input {
  display: block; width: 100%; min-width: 0; min-height: 2.65rem; padding: .4rem .55rem; font: inherit;
  font-size: 1rem; font-weight: 450; color: var(--ink); background: var(--surface); border: 1px solid var(--stroke); border-radius: .55rem;
}
.time-range { row-gap: .4rem; }
legend { padding: 0; margin-bottom: .35rem; font-weight: 570; }
input[type="datetime-local"] { font-variant-numeric: tabular-nums; }
details label { margin-top: .5rem; }
summary { width: fit-content; padding-block: .25rem; color: var(--secondary); font-weight: 550; }
.error, .delete-question, .scope-note { overflow-wrap: anywhere; }
.error { margin-top: .55rem; color: var(--error); }
.time-range .error { margin: 0; }
.scope-note { margin-top: .7rem; font-size: .94rem; color: var(--secondary); }
footer { justify-content: flex-end; flex-wrap: wrap; margin-top: 1.1rem; }
button { min-height: 2.75rem; padding: .4rem .85rem; font: inherit; font-weight: 570; border: 1px solid transparent; border-radius: .55rem; background: transparent; color: var(--ink); }
button:hover:enabled { background: var(--user-fill); }
.close { display: grid; place-items: center; min-width: 2.75rem; padding: 0; margin-inline-end: -.4rem; color: var(--secondary); }
.remove { margin-inline-end: auto; color: var(--error); }
.primary { background: var(--accent); color: var(--on-accent); }
.primary:hover:enabled { background: var(--button-hover); }
.danger { color: var(--surface); background: var(--error); }
.danger:hover:enabled { background: color-mix(in srgb, var(--error) 85%, var(--ink)); }
button:disabled { color: var(--disabled-ink); cursor: default; }
.primary:disabled { background: var(--disabled-fill); }
@media (max-width: 32rem) { .time-range { grid-template-columns: 1fr; } }
@media (forced-colors: active) { button { border-color: ButtonText; } }
</style>
