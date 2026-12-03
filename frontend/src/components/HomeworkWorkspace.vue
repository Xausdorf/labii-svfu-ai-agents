<script setup>
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import Icon from "./Icon.vue";
import HomeworkReview from "./HomeworkReview.vue";
import HomeworkSubmissions from "./HomeworkSubmissions.vue";
import { readSubmissionFile } from "../submission-file.js";
import "./homework.css";

const props = defineProps({
  selected: String,
  reviewOnOpen: Boolean,
  subject: Object,
  courses: { type: Array, required: true },
  models: { type: Array, required: true },
  model: String,
  call: { type: Function, required: true },
});
const emit = defineEmits(["open"]);
const rows = ref([]);
const reviews = ref([]);
const sources = ref([]);
const draft = ref(null);
const allSubjects = ref(false);
const filter = ref("");
const stage = ref("assignment");
const choosingReview = ref(false);
const incomingWork = ref(null);
const reviewFile = ref(null);
const fileError = ref("");
const readingFile = ref(false);
let openInReview = false;
const loading = ref(false);
const pending = ref("");
const error = ref("");
const notice = ref("");
const conflict = ref(null);
const preview = ref(null);
const previewDialog = ref(null);
const previewControl = ref(null);
const editor = ref(null);
const reviewEditor = ref(null);
const baseline = ref("");
const previewError = ref("");
let loadVersion = 0;
let seed = null;

const recipients = computed(() => {
  const index = new Map();
  for (const course of props.courses) if (course.group) index.set(recipient(course), course);
  return [...index.values()];
});
const filteredRows = computed(() => rows.value.filter(row => !filter.value || row.group === filter.value));
const groups = computed(() => [...new Set(rows.value.map(row => row.group))]);
const fieldTotal = computed(() => draft.value?.criteria.reduce((sum, criterion) => sum + (Number(criterion.max) || 0), 0) || 0);
const changed = computed(() => draft.value && JSON.stringify(draft.value) !== baseline.value);
const unsaved = computed(() => Boolean(changed.value || reviewEditor.value?.changed));
function canLeave() { return !unsaved.value || window.confirm("Выйти без сохранения правок?"); }
defineExpose({ canLeave });
function beforeUnload(event) {
  event.preventDefault();
  event.returnValue = "";
}
watch(unsaved, value => {
  if (value) window.addEventListener("beforeunload", beforeUnload);
  else window.removeEventListener("beforeunload", beforeUnload);
});
onUnmounted(() => window.removeEventListener("beforeunload", beforeUnload));

function recipient(course) { return JSON.stringify([course.id, course.group]); }
function sourceUrl(id) { return "/api/materials?source=" + encodeURIComponent(id); }
function dueLabel(value) {
  if (!value) return "Срок не задан";
  const [year, month, day] = value.slice(0, 10).split("-");
  return day + "." + month + "." + year + ", " + value.slice(11, 16);
}
function publicationLink(id) {
  const url = new URL(window.location.href);
  url.searchParams.set("view", "homework");
  url.searchParams.set("assignment", id);
  return url.href;
}

function readAssignment(assignment) {
  const { id, version, title, body, format, courseId, group, subjectId, dueAt, lessonId, aiDraft, publicationId, sourceIds, criteria } = assignment;
  draft.value = { id, version, title, body, format, courseId, group, subjectId, lessonId, aiDraft, publicationId,
    dueAt: dueAt?.slice(0, 16) || "", sourceIds: [...sourceIds], criteria: criteria.map(item => ({ ...item })) };
  baseline.value = JSON.stringify(draft.value);
}

function blank() {
  const [single] = recipients.value;
  return { id: crypto.randomUUID(), version: 0, title: "", body: "", format: "",
    courseId: recipients.value.length === 1 ? single.id : "", group: recipients.value.length === 1 ? single.group : "",
    subjectId: props.subject?.id || null, dueAt: "", lessonId: null, sourceIds: [],
    criteria: [], publicationId: null };
}

async function load() {
  const generation = ++loadVersion;
  const id = props.selected;
  if (!draft.value || draft.value.id !== id) {
    draft.value = null;
    baseline.value = "";
  }
  conflict.value = null;
  error.value = "";
  if (id === "new") {
    const source = seed;
    seed = null;
    readAssignment(source?.assignment || blank());
    sources.value = source?.sources || [];
    reviews.value = [];
    loading.value = false;
    return;
  }
  loading.value = true;
  try {
    if (id) {
      const result = await props.call("detail", { id });
      if (generation !== loadVersion) return;
      readAssignment(result.assignment);
      sources.value = result.sources;
      reviews.value = result.reviews;
    } else {
      const result = await props.call("list", { subjectId: allSubjects.value ? null : props.subject?.id || null });
      if (generation !== loadVersion) return;
      rows.value = result.assignments;
      if (!groups.value.includes(filter.value)) filter.value = "";
    }
  } catch (problem) {
    if (generation === loadVersion) error.value = problem.message;
  } finally {
    if (generation === loadVersion) loading.value = false;
  }
}

watch(() => [props.selected, props.subject?.id, props.reviewOnOpen], () => {
  stage.value = props.selected && (openInReview || props.reviewOnOpen) ? "review" : "assignment";
  if (!openInReview) incomingWork.value = null;
  openInReview = false;
  if (!props.selected) {
    incomingWork.value = null;
    choosingReview.value = false;
    reviewFile.value = null;
  }
  notice.value = "";
  load();
}, { immediate: true });
watch(allSubjects, load);

function chooseRecipient(value) {
  const [courseId, group] = value ? JSON.parse(value) : ["", ""];
  if (courseId !== draft.value.courseId) {
    draft.value.sourceIds = [];
    sources.value = [];
  }
  draft.value.lessonId = null;
  Object.assign(draft.value, { courseId, group });
}

async function run(action, operation) {
  if (pending.value) return;
  error.value = "";
  notice.value = "";
  conflict.value = null;
  pending.value = action;
  try { await operation(); }
  catch (problem) {
    error.value = problem.message;
    conflict.value = problem.code === "homework_conflict" ? problem.data.assignment : null;
  } finally { pending.value = ""; }
}

function openList() {
  emit("open", "");
}

function startNew(copy = false) {
  if (copy && draft.value) {
    seed = { assignment: { ...draft.value, id: crypto.randomUUID(), version: 0, publicationId: null, dueAt: "" },
      sources: [...sources.value] };
  }
  emit("open", "new");
}

async function persist() {
  if (!editor.value?.reportValidity()) return null;
  if (draft.value.version > 0 && !changed.value) return draft.value;
  const data = { ...draft.value, dueAt: draft.value.dueAt ? draft.value.dueAt + ":00+09:00" : null };
  const result = await props.call("save", data);
  readAssignment(result.assignment);
  return result.assignment;
}

function save() {
  return run("save", async () => {
    const result = await persist();
    if (!result) return;
    if (props.selected === "new") emit("open", result.id);
    await nextTick();
    notice.value = "Черновик сохранён.";
  });
}

function openPreview() {
  return run("preview", async () => {
    if (!editor.value?.reportValidity()) return;
    const required = [["body", "Введите условие задания."], ["format", "Укажите формат сдачи."],
      ["dueAt", "Укажите срок сдачи."], ["criteria", "Добавьте хотя бы один критерий."]];
    const missing = required.find(([key]) => key === "criteria" ? !draft.value.criteria.length : !draft.value[key].trim());
    if (missing) {
      error.value = missing[1];
      editor.value.querySelector("[data-homework-field=" + missing[0] + "]")?.focus();
      return;
    }
    const saved = await persist();
    if (!saved) return;
    const result = await props.call("preview", { id: saved.id, version: saved.version });
    if (!result.token) {
      readAssignment(result.assignment);
      return;
    }
    previewError.value = "";
    preview.value = result;
    await nextTick();
    previewDialog.value?.showModal();
  });
}

function closePreview() {
  previewDialog.value?.close();
  preview.value = null;
}

async function cancelPreview() {
  await run("cancel", async () => {
    const { assignment, token } = preview.value;
    const result = await props.call("cancel", { id: assignment.id, version: assignment.version, token });
    if (result.assignment.publicationId) readAssignment(result.assignment);
    closePreview();
    if (props.selected === "new" && draft.value.version) emit("open", draft.value.id);
  });
  if (!preview.value) {
    await nextTick();
    previewControl.value?.focus({ preventScroll: true });
  }
}

function publish() {
  return run("publish", async () => {
    const { assignment, token } = preview.value;
    previewError.value = "";
    let result;
    try {
      result = await props.call("confirm", { id: assignment.id, version: assignment.version, token });
    } catch (problem) {
      if (!problem.status || problem.status >= 500) {
        previewError.value = "Проверяем статус публикации…";
        result = await props.call("detail", { id: assignment.id }).catch(() => null);
        if (!result?.assignment.publicationId || result.assignment.version !== assignment.version) {
          previewError.value = "Статус пока не подтверждён. Повторите подтверждение.";
          return;
        }
      } else {
        previewError.value = problem.message;
        return;
      }
    }
    readAssignment(result.assignment);
    closePreview();
    if (props.selected === "new") emit("open", result.assignment.id);
    await nextTick();
    notice.value = "Задание опубликовано для " + result.assignment.group + ".";
    document.getElementById("homework-heading")?.focus({ preventScroll: true });
  });
}

function showAssignment() {
  if (stage.value !== "assignment" && canLeave()) stage.value = "assignment";
}

function showSubmissions() {
  if (stage.value !== "submissions" && canLeave()) stage.value = "submissions";
}

function chooseReview() {
  choosingReview.value = !choosingReview.value;
  fileError.value = "";
  if (!choosingReview.value) reviewFile.value = null;
}

async function attachForReview(event) {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file || readingFile.value) return;
  readingFile.value = true;
  fileError.value = "";
  try { reviewFile.value = await readSubmissionFile(file); }
  catch (problem) { fileError.value = problem.message; }
  finally { readingFile.value = false; }
}

function openRow(id) {
  openInReview = choosingReview.value;
  incomingWork.value = openInReview ? reviewFile.value : null;
  emit("open", id);
}

function openReviews() {
  if (changed.value) {
    error.value = "Сохраните изменения, чтобы проверить работу по актуальным критериям.";
    return;
  }
  stage.value = "review";
}

function reviewSubmission(submission) {
  incomingWork.value = submission;
  stage.value = "review";
}

async function refreshReviews() {
  const id = draft.value?.id;
  if (!id) return;
  try {
    const result = await props.call("detail", { id });
    if (draft.value?.id === id) reviews.value = result.reviews;
  } catch (problem) {
    error.value = problem.message;
  }
}

</script>

<template>
  <section class="homework" aria-labelledby="homework-heading">
    <div class="hw-inner">
      <header class="hw-head">
        <div>
          <button v-if="selected" type="button" class="hw-text-action hw-back" :disabled="Boolean(pending)" @click="openList">
            <Icon name="chevron-right" />К заданиям
          </button>
          <p v-else-if="subject && !allSubjects" class="hw-muted hw-scope">{{ subject.name }}</p>
          <h1 id="homework-heading" tabindex="-1">{{ selected ? (draft?.title || "Новое задание") : "Домашние задания" }}</h1>
          <p v-if="draft?.group" class="hw-meta">{{ recipients.find(r => r.id === draft.courseId && r.group === draft.group)?.name }} <span>{{ draft.group }}</span></p>
        </div>
        <div v-if="!selected" class="hw-actions">
          <button type="button" class="hw-button" :aria-pressed="choosingReview" @click="chooseReview">Проверить работу</button>
          <button type="button" class="hw-button hw-primary" @click="startNew()"><Icon name="plus" />Создать задание</button>
        </div>
        <span v-else-if="draft" class="hw-status" :class="{ 'is-published': draft.publicationId }">
          <Icon :name="draft.publicationId ? 'check' : 'pencil'" />{{ draft.publicationId ? "Опубликовано" : "Черновик" }}
        </span>
      </header>

      <p v-if="loading" class="hw-notice" role="status">Загружаем {{ selected ? "задание" : "список" }}…</p>
      <div v-if="error" class="hw-error" role="alert">
        <p>{{ error }}</p>
        <button v-if="conflict" class="hw-text-action" type="button" @click="load">Открыть актуальную версию</button>
        <button v-else-if="!draft && !loading" class="hw-text-action" type="button" @click="load">Повторить</button>
      </div>
      <p v-if="notice" class="hw-notice" role="status">{{ notice }}</p>

      <template v-if="!selected && !loading && !error">
        <section v-if="choosingReview && rows.length" class="hw-panel hw-review-pick" aria-labelledby="hw-review-pick">
          <h2 id="hw-review-pick">Выберите задание для проверки</h2>
          <label class="hw-field hw-file">Файл .sql
            <input type="file" accept=".sql" :disabled="readingFile" @change="attachForReview" />
          </label>
          <p v-if="reviewFile" class="hw-file-picked"><Icon name="file" />{{ reviewFile.filename }}</p>
          <p v-if="fileError" class="hw-error" role="alert">{{ fileError }}</p>
        </section>
        <div v-if="subject || rows.length" class="hw-filters">
          <div v-if="subject" class="hw-segment" role="group" aria-label="Область списка">
            <button type="button" :aria-pressed="!allSubjects" @click="allSubjects = false">Этот предмет</button>
            <button type="button" :aria-pressed="allSubjects" @click="allSubjects = true">Все задания</button>
          </div>
          <label v-if="groups.length > 1" class="hw-field hw-filter">
            <span class="sr-only">Группа</span>
            <select v-model="filter"><option value="">Все группы</option><option v-for="group in groups" :key="group">{{ group }}</option></select>
          </label>
        </div>
        <ul v-if="filteredRows.length" class="hw-list">
          <li v-for="row in filteredRows" :key="row.id">
            <button type="button" class="hw-record hw-assignment-row" :disabled="readingFile" @click="openRow(row.id)">
              <span class="hw-record-icon"><Icon name="file" /></span>
              <span class="hw-record-main"><strong>{{ row.title }}</strong><small>{{ row.course }} <span>{{ row.group }}</span></small></span>
              <span class="hw-record-due">{{ dueLabel(row.dueAt) }}<small v-if="row.dueAt">по Якутску</small></span>
              <span class="hw-status" :class="{ 'is-published': row.publicationId }">{{ row.publicationId ? "Опубликовано" : "Черновик" }}</span>
              <Icon name="chevron-right" />
            </button>
          </li>
        </ul>
        <div v-else class="hw-empty">
          <Icon name="file" />
          <h2>Заданий пока нет</h2>
          <p>Создайте задание вручную или попросите ассистента подготовить его по материалам занятия.</p>
        </div>
      </template>

      <template v-if="selected && draft && !loading">
        <nav v-if="draft.version" class="hw-tabs" aria-label="Разделы задания">
          <button type="button" :aria-current="stage === 'assignment' ? 'page' : undefined" @click="showAssignment">Задание</button>
          <button v-if="draft.publicationId" type="button" :aria-current="stage === 'submissions' ? 'page' : undefined" @click="showSubmissions">Ссылки и сдача</button>
          <button type="button" :aria-current="stage === 'review' ? 'page' : undefined" @click="openReviews">Проверить работу</button>
        </nav>

        <HomeworkReview v-if="stage === 'review'" ref="reviewEditor" :assignment="draft" :reviews="reviews" :key="draft.id"
          :models="models" :model="model" :call="call" :incoming="incomingWork" @edit="showAssignment" @saved="refreshReviews" />
        <HomeworkSubmissions v-else-if="stage === 'submissions'" :assignment="draft" :key="draft.id"
          :call="call" @review="reviewSubmission" />

        <template v-else-if="draft.publicationId">
          <div class="hw-editor-grid">
            <section class="hw-panel">
              <h2>Условие задания</h2>
              <p class="hw-read-text">{{ draft.body }}</p>
              <dl class="hw-details">
                <div><dt>Формат сдачи</dt><dd>{{ draft.format }}</dd></div>
                <div><dt>Срок сдачи</dt><dd>{{ dueLabel(draft.dueAt) }} по Якутску</dd></div>
              </dl>
            </section>
            <section class="hw-panel">
              <h2>Критерии</h2>
              <dl class="hw-rubric-read">
                <div v-for="(item, index) in draft.criteria" :key="index"><dt>{{ item.title }}</dt><dd>{{ item.max }} балл.</dd></div>
              </dl>
              <p class="hw-total">Максимум <strong>{{ fieldTotal }} балл.</strong></p>
              <div v-if="sources.length" class="hw-source-list">
                <h3>Источники</h3>
                <a v-for="source in sources" :key="source.id" :href="sourceUrl(source.id)" target="_blank" rel="noopener">{{ source.section }} <small>{{ source.document }}</small></a>
              </div>
            </section>
          </div>
          <div class="hw-publication">
            <div><strong>Запись публикации</strong><p><a :href="publicationLink(draft.id)">{{ draft.publicationId }}</a></p></div>
            <div class="hw-actions"><button type="button" class="hw-button hw-primary" @click="showSubmissions">Выдать ссылку студенту</button>
              <button type="button" class="hw-button" @click="startNew(true)">Копировать в черновик</button></div>
          </div>
        </template>

        <form v-else ref="editor" @submit.prevent="save">
          <fieldset class="hw-fields" :disabled="Boolean(pending)">
            <div class="hw-editor-grid">
              <section class="hw-panel hw-editor-main" aria-labelledby="hw-content">
                <h2 id="hw-content">Условие и сдача</h2>
                <p v-if="draft.aiDraft" class="hw-muted">Предложение ассистента. Сверьте условие с источниками перед публикацией.</p>
                <label class="hw-field">Название <input v-model="draft.title" maxlength="180" required placeholder="Например, Практика 4. SQL JOIN" /></label>
                <label class="hw-field">Курс и группа
                  <select :value="draft.courseId ? recipient({ id: draft.courseId, group: draft.group }) : ''" required @change="chooseRecipient($event.target.value)">
                    <option value="" disabled>Выберите получателя</option>
                    <option v-for="item in recipients" :key="recipient(item)" :value="recipient(item)">{{ item.name }} · {{ item.group }}</option>
                  </select>
                </label>
                <label class="hw-field">Условие задания
                  <textarea v-model="draft.body" data-homework-field="body" rows="7" maxlength="8000" placeholder="Что нужно сделать?" />
                </label>
                <label class="hw-field">Формат сдачи
                  <input v-model="draft.format" data-homework-field="format" maxlength="240" placeholder="Например, один файл .sql с комментариями" />
                </label>
                <label class="hw-field hw-date">Срок сдачи <span>по Якутску</span>
                  <input v-model="draft.dueAt" data-homework-field="dueAt" type="datetime-local" min="1900-01-01T00:00" max="9999-12-31T23:59" />
                </label>
              </section>
              <section class="hw-panel hw-editor-side" aria-labelledby="hw-criteria">
                <h2 id="hw-criteria">Критерии</h2>
                <p v-if="!draft.criteria.length" class="hw-muted">Добавьте критерии и максимальный балл по каждому.</p>
                <div v-for="(criterion, index) in draft.criteria" :key="index" class="hw-criterion">
                  <label class="hw-field"><span :class="{ 'sr-only': index }">Критерий <span v-if="index" class="sr-only">{{ index + 1 }}</span></span>
                    <input v-model="criterion.title" maxlength="180" placeholder="Что оценивается" required />
                  </label>
                  <label class="hw-field"><span :class="{ 'sr-only': index }">Баллы <span v-if="index" class="sr-only">за критерий {{ index + 1 }}</span></span>
                    <input v-model.number="criterion.max" type="number" min="1" max="100" required />
                  </label>
                  <button type="button" class="hw-button hw-icon-button" :aria-label="'Удалить критерий ' + (index + 1)" @click="draft.criteria.splice(index, 1)"><Icon name="close" /></button>
                </div>
                <button type="button" class="hw-text-action" data-homework-field="criteria" :disabled="draft.criteria.length >= 20"
                  @click="draft.criteria.push({ title: '', max: 1 })"><Icon name="plus" />Добавить критерий</button>
                <p v-if="draft.criteria.length" class="hw-total">Максимум <strong>{{ fieldTotal }} балл.</strong></p>
                <div v-if="sources.length" class="hw-source-list">
                  <h3>Источники</h3>
                  <a v-for="source in sources" :key="source.id" :href="sourceUrl(source.id)" target="_blank" rel="noopener">{{ source.section }} <small>{{ source.document }}</small></a>
                </div>
              </section>
            </div>
            <div class="hw-actions hw-editor-actions">
              <button type="submit" class="hw-button">{{ pending === "save" ? "Сохраняем…" : "Сохранить черновик" }}</button>
              <button ref="previewControl" type="button" class="hw-button hw-primary" @click="openPreview">{{ pending === "preview" ? "Готовим…" : "Предпросмотр публикации" }}</button>
            </div>
          </fieldset>
        </form>
      </template>
    </div>

    <dialog v-if="preview" ref="previewDialog" class="hw-dialog" aria-labelledby="hw-preview" @cancel.prevent="cancelPreview">
      <div class="hw-dialog-head">
        <div><p class="hw-muted">Предпросмотр публикации</p><h2 id="hw-preview">{{ preview.assignment.title }}</h2></div>
        <button type="button" class="hw-button hw-icon-button" aria-label="Закрыть предпросмотр" :disabled="Boolean(pending)" @click="cancelPreview"><Icon name="close" /></button>
      </div>
      <dl class="hw-details hw-preview-meta">
        <div><dt>Курс</dt><dd>{{ preview.assignment.course }}</dd></div>
        <div><dt>Группа</dt><dd>{{ preview.assignment.group }}</dd></div>
        <div><dt>Срок сдачи</dt><dd>{{ dueLabel(preview.assignment.dueAt) }} по Якутску</dd></div>
      </dl>
      <section><h3>Условие</h3><p class="hw-read-text">{{ preview.assignment.body }}</p></section>
      <section><h3>Формат сдачи</h3><p>{{ preview.assignment.format }}</p></section>
      <section><h3>Критерии</h3><dl class="hw-rubric-read">
        <div v-for="(item, index) in preview.assignment.criteria" :key="index"><dt>{{ item.title }}</dt><dd>{{ item.max }} балл.</dd></div>
      </dl></section>
      <p v-if="previewError || error" class="hw-error" role="status">{{ previewError || error }}</p>
      <footer class="hw-actions">
        <button type="button" class="hw-button" :disabled="Boolean(pending)" autofocus @click="cancelPreview">Вернуться к редактированию</button>
        <button type="button" class="hw-button hw-primary" :disabled="Boolean(pending)" @click="publish">
          {{ pending === "publish" ? "Публикуем…" : "Опубликовать для " + preview.assignment.group }}
        </button>
      </footer>
    </dialog>
  </section>
</template>
