<script setup>
import { dialogBackdrop } from "../dialog-backdrop.js";
import { computed, nextTick, onMounted, reactive, ref } from "vue";
import { courseNameKey, courseOptions } from "../course-options.js";
import Icon from "./Icon.vue";

const props = defineProps({
  lesson: { type: Object, default: null },
  day: { type: String, required: true },
  startMinute: { type: Number, default: 540 },
  courses: { type: Array, default: () => [] },
  courseId: { type: String, default: "" },
  subjects: { type: Array, default: () => [] },
  groups: { type: Array, default: () => [] },
  save: { type: Function, required: true },
  remove: Function,
});
const emit = defineEmits(["close", "saved"]);
const dialog = ref(null), heading = ref(null), courseSelect = ref(null), titleInput = ref(null), backButton = ref(null), deleteButton = ref(null);
const busy = ref(false), stale = ref(false), confirmDelete = ref(false), confirmDiscard = ref(false), error = ref("");
const continueButton = ref(null);
const minute = 60_000;
const zone = "+09:00";

// datetime-local always displays the supplied wall time, even outside Yakutsk.
const wallTime = ms => new Date(ms + 9 * 60 * minute).toISOString().slice(0, 16);
const asStamp = value => Date.parse(value + zone);
const defaultStart = Date.parse(props.day + "T00:00" + zone) + (props.startMinute ?? 540) * minute;
const lesson = props.lesson;
const options = computed(() => {
  const rows = [...props.courses];
  if (lesson?.course_id && !rows.some(course => course.id === lesson.course_id)) {
    rows.push({ id: lesson.course_id, name: lesson.course, group: lesson.group });
  }
  return courseOptions(rows, props.subjects);
});
const previousMatches = lesson ? options.value.filter(course => courseNameKey(course.name) === courseNameKey(lesson.course)) : [];
const initialCourseId = lesson
  ? lesson.course_id || (previousMatches.length === 1 ? previousMatches[0].id : previousMatches.length ? "" : null)
  : props.courseId || (options.value.length ? "" : null);
const initialStart = wallTime(lesson ? Date.parse(lesson.start) : defaultStart);
const initialEnd = wallTime(lesson ? Date.parse(lesson.end) : defaultStart + 90 * minute);
const draft = reactive({
  courseId: initialCourseId, course: lesson?.course ?? "", group: lesson?.group ?? "", topic: lesson?.topic ?? "",
  kind: lesson?.kind ?? "", room: lesson?.room ?? "", start: initialStart, end: initialEnd,
});
const original = { ...draft };
const dirty = computed(() => Object.keys(original).some(key => draft[key] !== original[key]));
const chosenCourse = computed(() => options.value.find(course => course.id === draft.courseId));
const takenName = computed(() => draft.courseId === null && draft.course.trim() && options.value.some(
  course => courseNameKey(course.name) === courseNameKey(draft.course)));
const courseName = computed(() => chosenCourse.value?.name || (draft.courseId === null ? draft.course.trim() : ""));
const groupOptions = computed(() => [...new Set([...props.groups, ...props.courses.map(c => c.group)].filter(Boolean))].sort());
const start = computed(() => lesson && draft.start === initialStart ? lesson.start : draft.start + zone);
const end = computed(() => lesson && draft.end === initialEnd ? lesson.end : draft.end + zone);
const invalidRange = computed(() => draft.start && draft.end && Date.parse(end.value) <= Date.parse(start.value));
const canSave = computed(() => !busy.value && !stale.value && courseName.value && !takenName.value
  && draft.start && draft.end && !invalidRange.value);

onMounted(() => {
  dialog.value.showModal();
  (lesson ? heading.value : titleInput.value || courseSelect.value).focus();
});

function close() {
  if (busy.value) return;
  dialog.value.close();
  emit("close");
}
async function requestClose() {
  if (busy.value) return;
  if (!dirty.value) return close();
  confirmDelete.value = false;
  confirmDiscard.value = true;
  await nextTick();
  continueButton.value?.focus();
}
async function resumeEdit() {
  confirmDiscard.value = false;
  await nextTick();
  (titleInput.value || courseSelect.value)?.focus();
}
async function chooseCourse() {
  error.value = "";
  if (draft.courseId !== null) return;
  await nextTick();
  titleInput.value?.focus();
}
function cancel() {
  if (confirmDiscard.value) return resumeEdit();
  if (confirmDelete.value && !stale.value) return showRemoval(false);
  return requestClose();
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
  if (confirmDiscard.value || busy.value || stale.value || (!confirmDelete.value && !canSave.value)) return;
  error.value = "";
  busy.value = true;
  try {
    if (confirmDelete.value) {
      await props.remove();
    } else {
      await props.save({
        course: courseName.value, ...(chosenCourse.value ? { courseId: chosenCourse.value.id } : {}),
        group: draft.group.trim(), topic: draft.topic.trim(),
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
  <dialog ref="dialog" class="event-editor glass-surface" lang="ru" aria-labelledby="event-editor-heading"
    v-on="dialogBackdrop" @cancel.stop.prevent="cancel">
    <form :aria-busy="busy" @submit.prevent="submit">
      <header>
        <h2 id="event-editor-heading" ref="heading" tabindex="-1">{{ confirmDiscard ? "Выйти без сохранения?" : confirmDelete ? "Удалить занятие?" : lesson ? "Редактировать занятие" : "Новое занятие" }}</h2>
        <button v-if="!confirmDiscard" type="button" class="close" aria-label="Закрыть редактор" :disabled="busy" @click="requestClose"><Icon name="close" /></button>
      </header>

      <div class="editor-body">
        <p v-if="confirmDiscard" class="delete-question">Правки занятия будут потеряны.</p>
        <p v-else-if="confirmDelete" class="delete-question">«{{ lesson.course }}» исчезнет из вашего календаря.</p>
        <fieldset v-else class="fields" :disabled="busy">
          <label v-if="options.length" class="wide">Курс или событие
            <select ref="courseSelect" v-model="draft.courseId" @change="chooseCourse">
              <option value="" disabled>Выберите курс</option>
              <option v-for="course in options" :key="course.id" :value="course.id">{{ course.label }}</option>
              <option :value="null">Новый курс или событие</option>
            </select>
          </label>
          <label v-if="draft.courseId === null" class="wide">Название курса или события
            <input ref="titleInput" v-model="draft.course" type="text" required maxlength="200" autocomplete="off"
              :aria-invalid="takenName ? 'true' : undefined" :aria-describedby="takenName ? 'event-course-error' : undefined">
            <span v-if="takenName" id="event-course-error" class="error" role="status">Такое название уже есть. Выберите нужный курс выше.</span>
          </label>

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
          <details class="wide">
            <summary>
              <span>Тема и вид занятия</span>
              <span v-if="draft.topic || draft.kind" class="details-value">{{ [draft.kind, draft.topic].filter(Boolean).join(" · ") }}</span>
            </summary>
            <label>Тема<input v-model="draft.topic" type="text" maxlength="300"></label>
            <label>Вид занятия<input v-model="draft.kind" type="text" maxlength="100" list="event-kinds"></label>
            <datalist id="event-kinds">
              <option value="Лекция" /><option value="Практика" /><option value="Семинар" /><option value="Консультация" />
            </datalist>
          </details>
        </fieldset>

        <p v-if="!confirmDelete && !confirmDiscard && lesson?.id?.startsWith('catalog:')" class="scope-note">Изменения увидите только вы.</p>
      </div>
      <p v-if="error" role="alert" class="error">{{ error }}</p>
      <footer>
        <template v-if="confirmDiscard">
          <button type="button" @click="close">Сбросить правки</button>
          <button ref="continueButton" type="button" class="primary" @click="resumeEdit">Продолжить правку</button>
        </template>
        <template v-else-if="confirmDelete">
          <button ref="backButton" type="button" :disabled="busy" @click="stale ? requestClose() : showRemoval(false)">{{ stale ? "Закрыть" : "Назад" }}</button>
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
  --editor-gutter: clamp(1rem, 4vw, 1.5rem);
  width: min(32rem, calc(100% - 1.5rem)); max-width: none; max-height: none; padding: 0;
  overflow: hidden; color: var(--ink); border-radius: var(--panel-radius);
}
.event-editor::backdrop { background: var(--scrim); }
form { display: flex; flex-direction: column; max-height: calc(100dvh - 1.625rem); }
header, footer { display: flex; align-items: center; gap: .5rem; flex: none; }
header { justify-content: space-between; padding: .85rem var(--editor-gutter) .45rem; }
h2 { margin: 0; font-size: 1.4rem; line-height: 1.18; font-weight: 620; letter-spacing: -.015em; }
h2:focus { outline: none; }
.editor-body { padding: .35rem var(--editor-gutter) .85rem; min-height: 0; overflow: auto; overscroll-behavior: contain; }
fieldset { min-inline-size: 0; padding: 0; margin: 0; border: 0; }
.fields, .time-range { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); column-gap: .8rem; row-gap: .9rem; }
.wide { grid-column: 1 / -1; }
label { display: grid; gap: .28rem; min-width: 0; color: var(--secondary); font-size: .91rem; font-weight: 550; }
input, select {
  display: block; width: 100%; min-width: 0; min-height: 2.65rem; padding: .4rem .65rem; font: inherit;
  font-size: 1rem; font-weight: 450; color: var(--ink); background: var(--control-surface, var(--surface));
  border: 1px solid var(--control-border, var(--stroke)); border-radius: var(--control-radius, .55rem);
  caret-color: var(--accent); box-shadow: var(--control-light);
}
:is(input, select):focus-visible { outline: 2px solid var(--focus); outline-offset: 0; }
select option { background: var(--surface); color: var(--ink); }
input[aria-invalid="true"] { border-color: var(--error); }
.time-range { row-gap: .4rem; }
legend { padding: 0; margin-bottom: .3rem; color: var(--ink); font-size: .95rem; font-weight: 580; }
input[type="datetime-local"] { font-variant-numeric: tabular-nums; }
details > label { margin-top: .6rem; }
summary {
  display: grid; grid-template-columns: minmax(0, 1fr) auto; align-content: center; align-items: center;
  min-height: 2.75rem; padding: .4rem 0; list-style: none; color: var(--ink); font-size: .95rem; font-weight: 570;
}
summary::-webkit-details-marker { display: none; }
summary::after {
  content: ""; grid-column: 2; grid-row: 1 / 3; width: .48rem; height: .48rem; margin: 0 .25rem .2rem .7rem;
  border: solid currentColor; border-width: 0 1.5px 1.5px 0; transform: rotate(45deg);
}
details[open] summary::after { margin-block: .2rem 0; transform: rotate(225deg); }
.details-value { grid-column: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: var(--secondary); font-weight: 450; }
details[open] .details-value { display: none; }
.error, .delete-question, .scope-note { overflow-wrap: anywhere; }
.error { color: var(--error); }
form > .error { margin: 0 var(--editor-gutter) .6rem; }
.scope-note { margin-top: .35rem; color: var(--secondary); font-size: .91rem; }
footer {
  justify-content: flex-end; flex-wrap: wrap; padding: .7rem var(--editor-gutter);
  border-top: 1px solid var(--glass-divider);
}
button {
  min-height: 2.75rem; padding: .4rem .95rem; font: inherit; font-weight: 570;
  border: 1px solid transparent; border-radius: var(--control-radius, .55rem); background: transparent; color: var(--ink);
}
button:hover:enabled { background: var(--control-hover, var(--user-fill)); }
.close { display: grid; place-items: center; min-width: 2.75rem; padding: 0; margin-inline-end: -.45rem; color: var(--secondary); }
.remove { margin-inline: -.5rem auto; color: var(--error); }
.primary { border-radius: 2rem; background: var(--primary-fill); color: var(--on-accent); box-shadow: var(--primary-shadow); }
.primary:hover:enabled { background: var(--button-hover); }
.danger { color: var(--surface); background: var(--error); }
.danger:hover:enabled { background: color-mix(in srgb, var(--error) 85%, var(--ink)); }
button:disabled { color: var(--disabled-ink); cursor: default; }
.primary:disabled, .danger:disabled { background: var(--disabled-fill); box-shadow: none; }
@media (max-width: 32rem) { .time-range { grid-template-columns: 1fr; } }
@media (max-height: 18rem) {
  .event-editor { max-height: calc(100dvh - .75rem); overflow: auto; }
  form { max-height: none; }
  .editor-body { overflow: visible; }
}
@media (forced-colors: active) { button { border-color: ButtonText; } }
</style>
