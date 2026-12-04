<script setup>
import { dialogBackdrop } from "../dialog-backdrop.js";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId } from "vue";
import { attachmentTypes, encodeFile, fileError, importCourseMappings, lessonTime, mapImportedCourses, validChanges } from "../calendar-proposal.js";
import { courseNameKey, courseOptions } from "../course-options.js";
import Icon from "./Icon.vue";

const props = defineProps({
  changes: Array,
  courses: { type: Array, default: () => [] },
  subjects: { type: Array, default: () => [] },
  profile: { type: Object, required: true },
  modelId: String,
  request: { type: Function, required: true },
  apply: { type: Function, required: true },
});
const emit = defineEmits(["close", "applied"]);
const dialog = ref(null), heading = ref(null), nameInput = ref(null);
const headingId = useId();
const file = ref(null), teacher = ref(props.profile.guest ? "" : props.profile.displayName || "");
const changes = ref(props.changes || []), selected = ref(new Set(changes.value.map((_, i) => i)));
const review = ref(Boolean(props.changes)), pending = ref(""), error = ref(""), warnings = ref([]);
const stale = ref(false);
const chosen = computed(() => changes.value.filter((_, index) => selected.value.has(index)));
const courseChoices = ref(new Map());
const availableCourses = computed(() => courseOptions(props.courses, props.subjects));
const courseMappings = computed(() => importCourseMappings(chosen.value, availableCourses.value, courseChoices.value));
const mappedChanges = computed(() => mapImportedCourses(chosen.value, courseMappings.value));
const sharedNewCourse = computed(() => {
  const names = courseMappings.value.filter(mapping => mapping.value === null).map(mapping => courseNameKey(mapping.name));
  return new Set(names).size < names.length;
});
const createCourse = "calendar:new-course";
const verbs = { create: "Добавить", update: "Изменить", delete: "Удалить" };
const commonAction = computed(() => {
  const actions = new Set(changes.value.map(change => change.action));
  return actions.size === 1 ? actions.values().next().value : "";
});
const title = computed(() => {
  if (!review.value) return "Импорт расписания";
  if (file.value) return "Занятия из расписания";
  if (!commonAction.value) return "Проверка изменений";
  return verbs[commonAction.value] + (changes.value.length === 1 ? " занятие?" : " занятия?");
});
const owner = props.profile.id;
let current = true, controller;

onMounted(() => { dialog.value.showModal(); heading.value.focus(); });
onBeforeUnmount(() => { current = false; controller?.abort(); });

function selectFile(event) {
  const candidate = event.target.files[0];
  if (!candidate) return;
  error.value = fileError(candidate);
  file.value = error.value ? null : candidate;
  if (error.value) event.target.value = "";
}
function close() {
  if (pending.value === "apply") return;
  controller?.abort();
  dialog.value.close();
  emit("close");
}
async function preview() {
  if (pending.value || !file.value || !teacher.value.trim()) return;
  pending.value = "preview";
  error.value = "";
  warnings.value = [];
  controller = new AbortController();
  try {
    const content = await encodeFile(file.value);
    if (!current) return;
    const result = await props.request("/api/calendar/import", {
      method: "POST", signal: controller.signal,
      headers: { "Content-Type": "application/json", "X-Account-Id": owner },
      body: JSON.stringify({ filename: file.value.name, content, teacher: teacher.value.trim(), model: props.modelId }),
    });
    if (!current) return;
    warnings.value = Array.isArray(result.warnings) ? result.warnings : [];
    if (result.needsTeacher || !result.calendarChanges?.length) {
      error.value = result.answer || "Для этого преподавателя занятия не найдены.";
      if (result.needsTeacher) nameInput.value?.focus();
      return;
    }
    if (!validChanges(result.calendarChanges)) throw new Error("Проверьте формат занятий в исходном файле.");
    changes.value = result.calendarChanges;
    selected.value = new Set(changes.value.map((_, i) => i));
    courseChoices.value.clear();
    review.value = true;
    stale.value = false;
    await nextTick();
    heading.value?.focus();
  } catch (cause) {
    if (current && !controller.signal.aborted) error.value = cause.message;
  } finally {
    pending.value = "";
  }
}
function choose(index, checked) {
  if (checked) selected.value.add(index);
  else selected.value.delete(index);
}
function toggleAll() {
  selected.value = selected.value.size === changes.value.length ? new Set() : new Set(changes.value.map((_, i) => i));
}
function chooseCourse(key, value) {
  courseChoices.value.set(key, value === createCourse ? null : value);
  error.value = "";
}
async function commit() {
  if (pending.value || !mappedChanges.value?.length || stale.value) return;
  pending.value = "apply";
  error.value = "";
  try {
    const result = await props.apply(mappedChanges.value, owner);
    if (!current) return;
    emit("applied", result);
  } catch (cause) {
    if (!current) return;
    error.value = cause.message || "Не удалось сохранить занятия. Попробуйте ещё раз.";
    stale.value = (cause.status === 409 && cause.code !== "course_choice_required")
      || ["calendar_conflict", "calendar_deleted", "lesson_unavailable"].includes(cause.code);
  } finally {
    pending.value = "";
  }
}
async function back() {
  review.value = false;
  warnings.value = [];
  error.value = "";
  await nextTick();
  heading.value?.focus();
}
function details(lesson) {
  return [lesson.group, lesson.kind, lesson.room && "ауд. " + lesson.room].filter(Boolean).join(" · ");
}
</script>

<template>
  <dialog ref="dialog" class="calendar-proposal glass-surface" :aria-labelledby="headingId" v-on="dialogBackdrop" @cancel.prevent="close">
    <form @submit.prevent="review ? commit() : preview()">
      <header>
        <h2 :id="headingId" ref="heading" tabindex="-1">{{ title }}</h2>
        <button type="button" class="icon-button" :disabled="pending === 'apply'" aria-label="Закрыть" @click="close"><Icon name="close" /></button>
      </header>
      <div class="proposal-body">
        <template v-if="!review">
          <label class="file-picker">
            <Icon name="file" />
            <span><strong>{{ file?.name || "Выбрать расписание" }}</strong><small>Таблица, документ или изображение · до 1 МБ</small></span>
            <input type="file" :accept="attachmentTypes" aria-label="Файл расписания" :disabled="!!pending" @change="selectFile">
          </label>
          <label class="teacher-label">ФИО преподавателя
            <input ref="nameInput" v-model="teacher" autocomplete="name" maxlength="160" required :disabled="!!pending"
              placeholder="Как в расписании деканата" />
          </label>
        </template>
        <template v-else>
          <p class="subheading">{{ file ? teacher + " · " : "" }}Время по Якутску</p>
          <fieldset v-if="courseMappings.length" class="import-courses" :disabled="!!pending || stale">
            <legend>Курсы для новых занятий</legend>
            <label v-for="mapping in courseMappings" :key="mapping.key">{{ [mapping.name, mapping.group].filter(Boolean).join(" · ") }}
              <select :value="mapping.value ?? createCourse" @change="chooseCourse(mapping.key, $event.target.value)">
                <option v-if="mapping.value === ''" value="" disabled selected>Выберите курс</option>
                <option v-if="mapping.canCreate" :value="createCourse" :selected="mapping.value === null">Создать курс</option>
                <option v-for="course in mapping.options" :key="course.id" :value="course.id" :selected="mapping.value === course.id">
                  {{ course.label }}
                </option>
              </select>
            </label>
            <p v-if="sharedNewCourse" class="muted">Строки с одинаковым новым названием будут добавлены в один курс.</p>
          </fieldset>
          <div v-if="changes.length > 1" class="batch-selection">
            <span role="status">Выбрано {{ selected.size }} из {{ changes.length }}</span>
            <button type="button" :disabled="!!pending || stale" @click="toggleAll">{{ selected.size === changes.length ? "Снять все" : "Выбрать все" }}</button>
          </div>
          <ul class="change-list" aria-label="Предлагаемые изменения">
            <li v-for="(change, index) in changes" :key="index">
              <label class="change">
                <input v-if="changes.length > 1" type="checkbox" :checked="selected.has(index)" :disabled="!!pending || stale"
                  @change="choose(index, $event.target.checked)" />
                <span>
                  <small v-if="!commonAction" class="action-label">{{ verbs[change.action] }}</small>
                  <strong>{{ change.lesson.course }}</strong>
                  <span class="when">{{ lessonTime(change.lesson) }}</span>
                  <span v-if="details(change.lesson)" class="muted">{{ details(change.lesson) }}</span>
                  <span v-if="change.lesson.topic" class="muted">{{ change.lesson.topic }}</span>
                </span>
              </label>
              <details v-if="change.action === 'update' && change.before">
                <summary>До изменения</summary>
                <span>{{ change.before.course }}</span>
                <span>{{ lessonTime(change.before) }}</span>
                <span>{{ details(change.before) }}</span>
                <span v-if="change.before.topic">{{ change.before.topic }}</span>
              </details>
            </li>
          </ul>
        </template>
        <ul v-if="warnings.length" class="warnings" aria-label="Замечания к расписанию">
          <li v-for="(warning, index) in warnings" :key="index">{{ warning }}</li>
        </ul>
        <p v-if="error" class="error" role="alert">{{ error }}</p>
        <p v-if="stale" class="muted">Запросите предпросмотр ещё раз, чтобы сверить изменения с текущим расписанием.</p>
      </div>
      <footer>
        <button v-if="review && file" type="button" :disabled="!!pending" @click="back">Назад</button>
        <button v-else type="button" :disabled="pending === 'apply'" @click="close">Отмена</button>
        <button v-if="review" type="submit" class="primary" :disabled="!!pending || !mappedChanges?.length || stale">
          {{ pending === "apply" ? "Сохраняем…" : verbs[commonAction] || "Применить" }}
        </button>
        <button v-else type="submit" class="primary" :disabled="!!pending || !file || !teacher.trim()">
          {{ pending === "preview" ? "Читаем расписание…" : "Показать занятия" }}
        </button>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
.calendar-proposal {
  width: min(33rem, calc(100% - 1.5rem)); max-width: none; max-height: min(43rem, calc(100dvh - 2rem));
  padding: 0; color: var(--ink); border-radius: var(--panel-radius); overflow: hidden;
}
.calendar-proposal::backdrop { background: var(--scrim); }
form { display: flex; flex-direction: column; max-height: inherit; }
header, footer { flex: none; display: flex; align-items: center; gap: .625rem; padding: .75rem 1.2rem; }
h2, p, ul { margin: 0; }
h2 { flex: 1; font-size: 1.4rem; font-weight: 640; line-height: 1.25; }
h2:focus { outline: none; }
.proposal-body { min-height: 0; overflow-y: auto; padding: .25rem 1.2rem 1rem; display: grid; gap: 1rem; }
button, .teacher-label input { min-height: 2.75rem; padding: .45rem .85rem; border-radius: var(--control-radius); font: inherit; }
button { border: 1px solid transparent; color: var(--ink); background: transparent; font-weight: 570; }
button:hover:enabled { background: var(--control-hover); }
.icon-button { display: grid; place-items: center; width: 2.75rem; padding: 0; }
.icon { width: 1.2rem; height: 1.2rem; flex: none; }
.file-picker { display: flex; align-items: center; gap: .8rem; padding: .9rem; position: relative; border: 1px dashed var(--control-border); border-radius: var(--control-radius); background: var(--control-surface); }
.file-picker:focus-within { outline: 2px solid var(--focus); outline-offset: 2px; }
.file-picker:hover { background: var(--control-hover); }
.file-picker input { position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0; cursor: pointer; }
.file-picker span, .change > span { display: grid; gap: .22rem; min-width: 0; overflow-wrap: anywhere; }
small, .muted, .subheading, details { color: var(--secondary); font-size: .94rem; }
.teacher-label, .import-courses label { display: grid; min-width: 0; gap: .35rem; font-weight: 580; overflow-wrap: anywhere; }
.teacher-label input, .import-courses select { width: 100%; min-width: 0; border: 1px solid var(--control-border); color: var(--ink); background: var(--control-surface); box-shadow: var(--control-light); caret-color: var(--accent); font-weight: 400; }
.import-courses { display: grid; gap: .65rem; margin: 0; padding: 0; border: 0; min-inline-size: 0; }
.import-courses legend { padding: 0; margin-bottom: .45rem; color: var(--secondary); font-size: .94rem; font-weight: 600; }
.import-courses select { min-height: 2.75rem; padding: .45rem .65rem; border-radius: var(--control-radius); font: inherit; }
.import-courses option { background: var(--surface); color: var(--ink); }
.change-list { list-style: none; padding: 0; }
.batch-selection { display: flex; align-items: center; justify-content: space-between; gap: .4rem; flex-wrap: wrap; }
.batch-selection button { text-decoration: underline; text-underline-offset: .16em; }
.change-list li { padding: .8rem 0; border-top: 1px solid var(--glass-divider); }
.change-list li:last-child { padding-bottom: 0; }
.change { display: flex; gap: .7rem; align-items: start; }
.change input { width: 1.1rem; height: 1.1rem; margin: .2rem 0 0; accent-color: var(--accent); flex: none; }
.change:has(input) { cursor: pointer; }
.change strong { font-size: 1.11rem; line-height: 1.25; }
.action-label { font-weight: 580; }
.when { font-variant-numeric: tabular-nums; }
details { margin-top: .5rem; }
details span { display: block; }
.warnings { padding-inline-start: 1.2rem; overflow-wrap: anywhere; }
.error { color: var(--error); }
footer { justify-content: flex-end; border-top: 1px solid var(--glass-divider); }
.primary { border-radius: 2rem; color: var(--on-accent); background: var(--primary-fill); box-shadow: var(--primary-shadow); }
.primary:hover:enabled { background: var(--button-hover); }
button:disabled { opacity: .55; cursor: default; }
.primary:disabled { opacity: 1; background: var(--disabled-fill); color: var(--disabled-ink); box-shadow: none; }
@media (forced-colors: active) { button, .file-picker { border: 1px solid ButtonText; } }
</style>
