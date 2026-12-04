<script setup>
import { dialogBackdrop } from "../dialog-backdrop.js";
import { computed, nextTick, onUnmounted, ref, watch } from "vue";
import AssistantReply from "./AssistantReply.vue";
import Icon from "./Icon.vue";
import HomeworkReview from "./HomeworkReview.vue";
import HomeworkPublication from "./HomeworkPublication.vue";
import { dueLabel } from "../homework.js";
import { courseOptions } from "../course-options.js";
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
const publishedOnly = ref(false);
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
const deleteDialog = ref(null);
const editor = ref(null);
const reviewEditor = ref(null);
const baseline = ref("");
let loadVersion = 0;
let seed = null;

const recipients = computed(() => {
  const index = new Map();
  for (const course of props.courses) if (course.group) index.set(recipient(course), course);
  return [...index.values()];
});
const activeCourseId = computed(() => props.subject?.id ? "subject:" + props.subject.id : "");
const newRecipients = computed(() => activeCourseId.value
  ? recipients.value.filter(course => course.id === activeCourseId.value) : recipients.value);
const noCourseGroups = computed(() => activeCourseId.value && !newRecipients.value.length);
const editorRecipients = computed(() => props.selected === "new" ? newRecipients.value : recipients.value);
const currentRecipient = computed(() => draft.value?.courseId && draft.value.group
  ? recipient({ id: draft.value.courseId, group: draft.value.group }) : "");
const previousRecipient = computed(() => props.selected !== "new" && currentRecipient.value
  && !editorRecipients.value.some(course => recipient(course) === currentRecipient.value));
const recipientNames = computed(() => new Map(courseOptions(props.courses.map(({ id, name }) => ({ id, name })))
  .map(course => [course.id, course.label])));
const announcement = computed(() => draft.value?.kind === "announcement");
const filteredRows = computed(() => rows.value.filter(row => (!filter.value || row.group === filter.value)
  && (!publishedOnly.value || row.publicationId) && (!choosingReview.value || row.kind !== "announcement")));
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
function publicationLink(id) {
  const url = new URL(window.location.href);
  url.searchParams.set("view", "homework");
  url.searchParams.set("assignment", id);
  return url.href;
}

function readAssignment(assignment) {
  const { id, version, title, body, format, courseId, course, group, subjectId, dueAt, lessonId, aiDraft, publicationId, sourceIds, criteria } = assignment;
  draft.value = { id, version, title, body, format, courseId, course, group, subjectId, lessonId, aiDraft, publicationId,
    ...(assignment.kind === "announcement" ? { kind: "announcement", announcementDate: assignment.announcementDate || "" } : {}),
    dueAt: dueAt?.slice(0, 16) || "", sourceIds: [...sourceIds], criteria: criteria.map(item => ({ ...item })) };
  if (announcement.value) stage.value = "assignment";
  baseline.value = JSON.stringify(draft.value);
}

function blank() {
  const [single] = newRecipients.value.length === 1 ? newRecipients.value : [];
  return { id: crypto.randomUUID(), version: 0, title: "", body: "", format: "",
    courseId: single?.id || activeCourseId.value, group: single?.group || "",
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

function startNew(copy = false, kind = "assignment") {
  if (copy && draft.value) {
    const defaults = blank();
    const keepRecipient = newRecipients.value.some(course => recipient(course) === currentRecipient.value);
    const { courseId, group } = keepRecipient ? draft.value : defaults;
    const keepSources = courseId === draft.value.courseId;
    seed = { assignment: { ...draft.value, id: defaults.id, version: 0, publicationId: null, dueAt: "",
      courseId, group, subjectId: defaults.subjectId, lessonId: keepRecipient ? draft.value.lessonId : null,
      sourceIds: keepSources ? draft.value.sourceIds : [] }, sources: keepSources ? [...sources.value] : [] };
  } else if (kind === "announcement") seed = { assignment: { ...blank(), kind }, sources: [] };
  emit("open", "new");
}

async function persist() {
  if ((props.selected === "new" && !currentRecipient.value) || !editor.value?.reportValidity()) return null;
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
    const required = announcement.value ? [["body", "Введите текст объявления."]] : [["body", "Введите условие задания."], ["format", "Укажите формат сдачи."],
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
    preview.value = result;
  });
}

async function finishPreview(assignment, published, cancelError) {
  if (assignment) readAssignment(assignment);
  preview.value = null;
  if (props.selected === "new" && draft.value.version) emit("open", draft.value.id);
  if (cancelError) error.value = cancelError;
  if (published) {
    await nextTick();
    notice.value = (assignment.kind === "announcement" ? "Объявление" : "Задание") + " опубликовано для " + assignment.group + ".";
    document.getElementById("homework-heading")?.focus({ preventScroll: true });
  }
}

function removeAssignment() {
  const { id, version, publicationId } = draft.value;
  return run("delete", async () => {
    try {
      await props.call("delete", { id, version, published: Boolean(publicationId) });
    } catch (problem) {
      if (problem.code !== "homework_unavailable") {
        deleteDialog.value?.close();
        throw problem;
      }
    }
    deleteDialog.value?.close();
    baseline.value = JSON.stringify(draft.value);
    openList();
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
            <Icon name="chevron-right" />К списку
          </button>
          <h1 id="homework-heading" tabindex="-1">{{ selected ? (draft?.title || (announcement ? "Новое объявление" : "Новое задание")) : "Задания и объявления" }}</h1>
          <p v-if="draft?.group" class="hw-meta">{{ recipients.find(r => r.id === draft.courseId && r.group === draft.group)?.name || draft.course }} <span>{{ draft.group }}</span></p>
        </div>
        <div v-if="!selected" class="hw-actions">
          <button type="button" class="hw-button" :aria-pressed="choosingReview" @click="chooseReview">Проверить работу</button>
          <button type="button" class="hw-button" @click="startNew(false, 'announcement')">Создать объявление</button>
          <button type="button" class="hw-button hw-primary" @click="startNew()"><Icon name="plus" />Создать задание</button>
        </div>
        <div v-else-if="draft" class="hw-actions">
          <span class="hw-status" :class="{ 'is-published': draft.publicationId }">
            <Icon :name="draft.publicationId ? 'check' : 'pencil'" />{{ draft.publicationId ? "Опубликовано" : "Черновик" }}
          </span>
          <button v-if="draft.version && stage === 'assignment'" type="button" class="hw-text-action hw-danger"
            :disabled="loading || Boolean(pending)" @click="deleteDialog?.showModal()">{{ announcement ? "Удалить объявление" : "Удалить задание" }}</button>
        </div>
      </header>

      <p v-if="loading" class="hw-notice" role="status">Загружаем {{ selected ? "задание" : "список" }}…</p>
      <div v-if="error" class="hw-error" role="alert">
        <p>{{ error }}</p>
        <button v-if="conflict" class="hw-text-action" type="button" @click="load">Открыть актуальную версию</button>
        <button v-else-if="!draft && !loading" class="hw-text-action" type="button" @click="load">Повторить</button>
      </div>
      <p v-if="notice" class="hw-notice" role="status">{{ notice }}</p>
      <p v-if="noCourseGroups && (!selected || selected === 'new')"
        id="hw-course-groups" class="hw-notice">Добавьте в календарь занятие с группой для этого курса.</p>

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
          <label v-if="rows.length" class="hw-filter"><input v-model="publishedOnly" type="checkbox" /> Только опубликованные</label>
          <div v-if="subject" class="hw-segment" role="group" aria-label="Область списка">
            <button type="button" :aria-pressed="!allSubjects" @click="allSubjects = false">Этот курс</button>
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
              <span class="hw-record-main"><strong>{{ row.title }}</strong><small>{{ row.kind === "announcement" ? "Объявление · " : "" }}{{ row.course }} <span>{{ row.group }}</span></small></span>
              <span class="hw-record-due">{{ row.kind === 'announcement' ? row.announcementDate : dueLabel(row.dueAt) }}<small v-if="row.kind !== 'announcement' && row.dueAt">по Якутску</small></span>
              <span class="hw-status" :class="{ 'is-published': row.publicationId }">{{ row.publicationId ? "Опубликовано" : "Черновик" }}</span>
              <Icon name="chevron-right" />
            </button>
          </li>
        </ul>
        <div v-else class="hw-empty">
          <Icon name="file" />
          <h2>{{ publishedOnly ? "Опубликованных записей нет" : rows.length ? "Заданий по этим фильтрам нет" : "Заданий и объявлений пока нет" }}</h2>
          <p v-if="!rows.length">Создайте черновик здесь или попросите ассистента подготовить его в чате.</p>
        </div>
      </template>

      <template v-if="selected && draft && !loading">
        <nav v-if="draft.version && !announcement" class="hw-tabs" aria-label="Разделы задания">
          <button type="button" :aria-current="stage === 'assignment' ? 'page' : undefined" @click="showAssignment">Задание</button>
          <button v-if="draft.publicationId" type="button" :aria-current="stage === 'submissions' ? 'page' : undefined" @click="showSubmissions">Ссылки и сдача</button>
          <button type="button" :aria-current="stage === 'review' ? 'page' : undefined" @click="openReviews">Проверить работу</button>
        </nav>

        <HomeworkReview v-if="stage === 'review'" ref="reviewEditor" :assignment="draft" :reviews="reviews" :key="draft.id"
          :models="models" :model="model" :sources="sources" :call="call" :incoming="incomingWork" @edit="showAssignment" @saved="refreshReviews" />
        <HomeworkSubmissions v-else-if="stage === 'submissions'" :assignment="draft" :key="draft.id"
          :call="call" @review="reviewSubmission" />

        <template v-else-if="draft.publicationId">
          <div class="hw-editor-grid">
            <section class="hw-panel">
              <h2>{{ announcement ? "Текст объявления" : "Условие задания" }}</h2>
              <p v-if="announcement" class="hw-read-text">{{ draft.body }}</p>
              <AssistantReply v-else :text="draft.body" :first-heading-level="3" />
              <div v-if="announcement && sources.length" class="hw-source-list">
                <h3>Источники</h3>
                <a v-for="source in sources" :key="source.id" :href="sourceUrl(source.id)" target="_blank" rel="noopener">{{ source.section || source.document }} <small v-if="source.section">{{ source.document }}</small></a>
              </div>
              <dl class="hw-details">
                <div v-if="!announcement"><dt>Формат сдачи</dt><dd>{{ draft.format }}</dd></div>
                <div v-if="announcement"><dt>Дата или срок</dt><dd>{{ draft.announcementDate || "Не указаны" }}</dd></div>
                <div v-else><dt>Срок сдачи</dt><dd>{{ dueLabel(draft.dueAt) }} по Якутску</dd></div>
              </dl>
            </section>
            <section v-if="!announcement" class="hw-panel">
              <h2>Критерии</h2>
              <dl class="hw-rubric-read">
                <div v-for="(item, index) in draft.criteria" :key="index"><dt>{{ item.title }}</dt><dd>{{ item.max }} б.</dd></div>
              </dl>
              <p class="hw-total">Максимум <strong>{{ fieldTotal }} б.</strong></p>
              <div v-if="sources.length" class="hw-source-list">
                <h3>Источники</h3>
                <a v-for="source in sources" :key="source.id" :href="sourceUrl(source.id)" target="_blank" rel="noopener">{{ source.section }} <small>{{ source.document }}</small></a>
              </div>
            </section>
          </div>
          <div class="hw-publication">
            <div><strong>Запись публикации</strong><p><a :href="publicationLink(draft.id)">{{ draft.publicationId }}</a></p></div>
            <div class="hw-actions"><button v-if="!announcement" type="button" class="hw-button hw-primary" @click="showSubmissions">Выдать ссылку студенту</button>
              <button type="button" class="hw-button" @click="startNew(true)">Копировать в черновик</button></div>
          </div>
        </template>

        <form v-else ref="editor" @submit.prevent="save">
          <fieldset class="hw-fields" :disabled="Boolean(pending)">
            <div class="hw-editor-grid">
              <section class="hw-panel hw-editor-main" aria-labelledby="hw-content">
                <h2 id="hw-content">{{ announcement ? "Объявление" : "Условие и сдача" }}</h2>
                <p v-if="draft.aiDraft && !announcement" class="hw-muted">Предложение ассистента. Сверьте условие с источниками перед публикацией.</p>
                <label class="hw-field">{{ announcement ? "Тема" : "Название" }} <input v-model="draft.title" maxlength="180" required :placeholder="announcement ? 'Например, Консультация перед зачётом' : 'Например, Практика 4. SQL JOIN'" /></label>
                <label class="hw-field">Курс и группа
                  <select :value="currentRecipient" required :disabled="selected === 'new' && noCourseGroups"
                    :aria-describedby="selected === 'new' && noCourseGroups ? 'hw-course-groups' : undefined"
                    @change="chooseRecipient($event.target.value)">
                    <option value="" disabled>Выберите получателя</option>
                    <option v-if="previousRecipient" :value="currentRecipient">{{ draft.course }} · {{ draft.group }}</option>
                    <option v-for="item in editorRecipients" :key="recipient(item)" :value="recipient(item)">{{ recipientNames.get(item.id) || item.name }} · {{ item.group }}</option>
                  </select>
                </label>
                <label class="hw-field">{{ announcement ? "Текст объявления" : "Условие задания" }}
                  <textarea v-model="draft.body" data-homework-field="body" rows="7" maxlength="8000" :placeholder="announcement ? 'Что сообщить группе?' : 'Что нужно сделать?'" />
                </label>
                <label v-if="!announcement" class="hw-field">Формат сдачи
                  <input v-model="draft.format" data-homework-field="format" maxlength="240" placeholder="Например, один файл .sql с комментариями" />
                </label>
                <label v-if="announcement" class="hw-field">Дата или срок <span>необязательно</span>
                  <input v-model="draft.announcementDate" maxlength="160" placeholder="Например, 9 декабря" />
                </label>
                <label v-else class="hw-field hw-date">Срок сдачи <span>по Якутску</span>
                  <input v-model="draft.dueAt" data-homework-field="dueAt" type="datetime-local" min="1900-01-01T00:00" max="9999-12-31T23:59" />
                </label>
                <div v-if="announcement && sources.length" class="hw-source-list">
                  <h3>Источники</h3>
                  <a v-for="source in sources" :key="source.id" :href="sourceUrl(source.id)" target="_blank" rel="noopener">{{ source.section || source.document }} <small v-if="source.section">{{ source.document }}</small></a>
                </div>
              </section>
              <section v-if="!announcement" class="hw-panel hw-editor-side" aria-labelledby="hw-criteria">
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
                <p v-if="draft.criteria.length" class="hw-total">Максимум <strong>{{ fieldTotal }} б.</strong></p>
                <div v-if="sources.length" class="hw-source-list">
                  <h3>Источники</h3>
                  <a v-for="source in sources" :key="source.id" :href="sourceUrl(source.id)" target="_blank" rel="noopener">{{ source.section }} <small>{{ source.document }}</small></a>
                </div>
              </section>
            </div>
            <div class="hw-actions hw-editor-actions">
              <button type="submit" class="hw-button" :disabled="selected === 'new' && noCourseGroups">{{ pending === "save" ? "Сохраняем…" : "Сохранить черновик" }}</button>
              <button type="button" class="hw-button hw-primary" :disabled="selected === 'new' && noCourseGroups"
                @click="openPreview">{{ pending === "preview" ? "Готовим…" : "Предпросмотр публикации" }}</button>
            </div>
          </fieldset>
        </form>
      </template>
    </div>

    <HomeworkPublication v-if="preview" :preview="preview" :call="call"
      @cancelled="(assignment, error) => finishPreview(assignment, false, error)" @published="finishPreview($event, true)" />

    <dialog v-if="draft?.version" ref="deleteDialog" class="hw-dialog" aria-labelledby="hw-delete"
      v-on="dialogBackdrop" @cancel="pending && $event.preventDefault()">
      <h2 id="hw-delete">{{ announcement ? "Удалить объявление?" : "Удалить задание?" }}</h2>
      <p>«{{ draft.title }}» исчезнет из списка.<template v-if="!announcement"> Связанные работы и отзывы будут удалены.</template></p>
      <p v-if="draft.publicationId && !announcement">Выданные студентам ссылки перестанут работать.</p>
      <footer class="hw-actions">
        <button type="button" class="hw-button" autofocus :disabled="Boolean(pending)" @click="deleteDialog.close()">Отмена</button>
        <button type="button" class="hw-button hw-danger" :disabled="Boolean(pending)" @click="removeAssignment">
          {{ pending === "delete" ? "Удаляем…" : "Удалить задание" }}
        </button>
      </footer>
    </dialog>
  </section>
</template>
