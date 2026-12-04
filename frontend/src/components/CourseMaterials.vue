<script setup>
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { encodeFile } from "../calendar-proposal.js";
import { courseOptions, isLegacyCalendarCourse, ownedCourseOptions } from "../course-options.js";
import AssistantReply from "./AssistantReply.vue";
import Icon from "./Icon.vue";

const props = defineProps({
  call: { type: Function, required: true },
  guest: Boolean,
  subjectId: String,
  subjects: { type: Array, default: () => [] },
  workspaceCourses: { type: Array, default: () => [] },
  linkCourse: Function,
});
defineEmits(["login"]);

const courses = ref([]);
const materials = ref([]);
const courseId = ref("");
const current = ref(null);
const selected = ref("");
const loading = ref(false);
const opening = ref(false);
const uploading = ref(false);
const loadError = ref("");
const openError = ref("");
const uploadError = ref("");
const announcement = ref("");
const input = ref(null);
const editor = ref(null);
const editButton = ref(null);
const linkOpen = ref(false), linking = ref(false), linkTarget = ref(""), linkError = ref("");
const newSubject = "new-subject";
const linkSelect = ref(null), linkButton = ref(null), courseSelect = ref(null);
const materialCourseOptions = computed(() => {
  const ids = new Set(courses.value.map(course => course.id));
  const workspace = props.workspaceCourses.filter(course => ids.has(course.id));
  return courseOptions([...courses.value, ...workspace], props.subjects.filter(subject => ids.has("subject:" + subject.id)));
});
const linkOptions = computed(() => ownedCourseOptions(props.workspaceCourses, props.subjects));
const selectedCourse = computed(() => materialCourseOptions.value.find(course => course.id === courseId.value));
const canLinkCourse = computed(() => props.linkCourse && selectedCourse.value && isLegacyCalendarCourse(courseId.value));
const linkSubject = computed(() => linkOptions.value.find(course => course.id === linkTarget.value));
const draft = ref(null);
const editError = ref("");
const conflict = ref(false);
const saving = ref(false);
let previewRequest = 0;

const rows = computed(() => materials.value.filter(row => row.courseId === courseId.value));
const editing = computed(() => draft.value !== null);
const dirty = computed(() => editing.value && draft.value !== current.value?.text);

function canLeave() {
  return !saving.value && !linking.value && (!dirty.value || window.confirm("Выйти без сохранения правок?"));
}
defineExpose({ canLeave });

function beforeUnload(event) {
  if (!dirty.value) return;
  event.preventDefault();
  event.returnValue = "";
}

async function beginEdit() {
  announcement.value = "";
  draft.value = current.value.text;
  await nextTick();
  editor.value?.focus();
}

async function endEdit() {
  draft.value = null;
  editError.value = "";
  conflict.value = false;
  await nextTick();
  editButton.value?.focus({ preventScroll: true });
}

async function save() {
  if (saving.value || !dirty.value || !draft.value.trim()) return;
  saving.value = true;
  editError.value = "";
  try {
    const { id, version } = current.value;
    const { material } = await props.call("edit", { id, version, text: draft.value });
    current.value = material;
    announcement.value = "Правки сохранены.";
    await endEdit();
  } catch (error) {
    conflict.value = error.code === "material_conflict";
    editError.value = error.message;
  } finally {
    saving.value = false;
  }
}

async function openLatest() {
  if (!canLeave()) return;
  const id = current.value.id;
  await endEdit();
  await open(id);
}

async function load(preferredCourse = courseId.value) {
  if (props.guest || loading.value) return;
  loading.value = true;
  loadError.value = "";
  try {
    const result = await props.call("list", {});
    courses.value = result.courses;
    materials.value = result.materials;
    if (courses.value.some(item => item.id === preferredCourse)) {
      if (preferredCourse !== courseId.value) chooseCourse(preferredCourse);
    } else {
      const subject = courses.value.find(item => item.id === "subject:" + props.subjectId);
      chooseCourse(subject?.id || courses.value[0]?.id || "");
    }
  } catch (error) {
    loadError.value = error.message;
  } finally {
    loading.value = false;
  }
}

function chooseCourse(id) {
  if (editing.value) endEdit();
  previewRequest++;
  courseId.value = id;
  selected.value = "";
  current.value = null;
  opening.value = false;
  openError.value = "";
  uploadError.value = "";
  announcement.value = "";
  linkOpen.value = false;
  linkTarget.value = "";
  linkError.value = "";
}

async function showLink(open) {
  linkOpen.value = open;
  linkTarget.value = "";
  linkError.value = "";
  await nextTick();
  (open ? linkSelect.value : linkButton.value)?.focus();
}

function chooseLinkTarget(value) {
  linkTarget.value = value === newSubject ? null : value;
  linkError.value = "";
}

async function confirmLink() {
  if (!canLinkCourse.value || linking.value || loading.value || uploading.value || editing.value
      || (!linkSubject.value && linkTarget.value !== null)) return;
  linking.value = true;
  linkError.value = "";
  const targetName = linkSubject.value?.name || selectedCourse.value.name;
  const separate = linkTarget.value === null;
  let linked = false;
  try {
    const result = await props.linkCourse({
      courseId: courseId.value, subjectId: linkSubject.value?.id.slice("subject:".length) ?? null,
    });
    chooseCourse(result.courseId);
    await load(result.courseId);
    announcement.value = separate ? `Создан курс «${targetName}».` : `Материалы и занятия перенесены в курс «${targetName}».`;
    linked = true;
  } catch (error) {
    linkError.value = error.message || "Не удалось связать курсы. Попробуйте ещё раз.";
  } finally {
    linking.value = false;
  }
  if (linked) {
    await nextTick();
    courseSelect.value?.focus({ preventScroll: true });
  }
}

async function open(id) {
  const request = ++previewRequest;
  selected.value = id;
  current.value = null;
  opening.value = true;
  openError.value = "";
  try {
    const result = await props.call("detail", { id });
    if (request === previewRequest) current.value = result.material;
  } catch (error) {
    if (request === previewRequest) openError.value = error.message;
  } finally {
    if (request === previewRequest) opening.value = false;
  }
}

async function upload(event) {
  const file = event.target.files?.[0];
  event.target.value = "";
  if (!file || uploading.value || linking.value || !courseId.value) return;
  uploadError.value = "";
  announcement.value = "";
  if (!/\.(?:txt|md|pdf)$/i.test(file.name)) {
    uploadError.value = "Выберите файл TXT, Markdown (.md) или PDF.";
    return;
  }
  if (!file.size || file.size > 1024 * 1024) {
    uploadError.value = "Выберите непустой файл размером до 1 МБ.";
    return;
  }
  const course = courseId.value;
  uploading.value = true;
  try {
    const { material } = await props.call("upload", { courseId: course, filename: file.name, content: await encodeFile(file) });
    const { text, ...summary } = material;
    materials.value = [summary, ...materials.value.filter(row => row.id !== material.id)];
    if (course !== courseId.value) return;
    previewRequest++;
    selected.value = material.id;
    current.value = { ...summary, text };
    opening.value = false;
    openError.value = "";
    announcement.value = "Материал загружен.";
  } catch (error) {
    uploadError.value = error.message;
  } finally {
    uploading.value = false;
  }
}

onMounted(() => {
  window.addEventListener("beforeunload", beforeUnload);
  load();
});
onUnmounted(() => window.removeEventListener("beforeunload", beforeUnload));
watch(() => props.subjects.map(({ id, name }) => [id, name]), () => {
  if (!linking.value) load();
});
</script>

<template>
  <section class="course-materials" aria-labelledby="materials-heading">
    <h1 id="materials-heading">Материалы курса</h1>
    <div v-if="guest" class="materials-empty">
      <p>Войдите в аккаунт, чтобы открыть и загрузить материалы своих курсов.</p>
      <button type="button" class="materials-action" @click="$emit('login')">Войти в аккаунт</button>
    </div>
    <p v-else-if="loading && !courses.length" role="status">Загружаем список курсов…</p>
    <div v-else-if="loadError" class="materials-error" role="alert">
      <p>{{ loadError }}</p>
      <button type="button" class="materials-secondary" @click="load()">Повторить</button>
    </div>
    <p v-else-if="!courses.length" class="materials-empty">Создайте курс в левой панели или добавьте занятие в календарь, чтобы загрузить материалы.</p>
    <template v-else>
      <div class="materials-toolbar">
        <div class="materials-course-field">
          <label for="materials-course">Курс</label>
          <select id="materials-course" ref="courseSelect" :value="courseId" :disabled="loading || uploading || editing || linking" @change="chooseCourse($event.target.value)">
            <option v-for="course in materialCourseOptions" :key="course.id" :value="course.id">{{ course.label }}</option>
          </select>
        </div>
        <div class="materials-upload">
          <button type="button" class="materials-action" aria-describedby="materials-formats" :disabled="uploading || editing || linking" @click="input.click()">
            <Icon name="plus" />{{ uploading ? "Загружаем…" : "Загрузить файл" }}
          </button>
          <input ref="input" type="file" accept=".txt,.md,.pdf" hidden @change="upload">
        </div>
      </div>
      <p id="materials-formats" class="materials-hint">TXT, Markdown или PDF с текстом · до 1 МБ</p>
      <template v-if="canLinkCourse">
        <button v-if="!linkOpen" ref="linkButton" type="button" class="materials-secondary materials-link"
          :disabled="loading || uploading || editing" @click="showLink(true)">Связать с моим курсом</button>
        <form v-else class="material-link-form" :aria-busy="linking" @submit.prevent="confirmLink">
          <div class="materials-course-field">
            <label for="materials-link-target">Куда перенести «{{ selectedCourse.label }}»</label>
            <select id="materials-link-target" ref="linkSelect" :value="linkTarget ?? newSubject" :disabled="linking"
              @change="chooseLinkTarget($event.target.value)">
              <option value="" disabled>Выберите курс</option>
              <option v-for="subject in linkOptions" :key="subject.id" :value="subject.id">{{ subject.label }}</option>
              <option :value="newSubject">Создать отдельный курс</option>
            </select>
          </div>
          <p v-if="linkSubject">Занятия и материалы курса «{{ selectedCourse.label }}» появятся в курсе «{{ linkSubject.label }}».</p>
          <p v-else-if="linkTarget === null">«{{ selectedCourse.name }}» появится в списке ваших курсов вместе с занятиями и материалами.</p>
          <p v-if="linkError" role="alert" class="materials-error">{{ linkError }}</p>
          <div class="material-edit-actions">
            <button type="submit" class="materials-action" :disabled="linkTarget === '' || linking || loading || uploading || editing">
              {{ linking ? "Сохраняем…" : linkTarget === null ? "Создать курс" : "Связать курсы" }}
            </button>
            <button type="button" class="materials-secondary" :disabled="linking" @click="showLink(false)">Отмена</button>
            <button v-if="linkError" type="button" class="materials-secondary" :disabled="linking || loading" @click="load()">Обновить список</button>
          </div>
        </form>
      </template>
      <p v-if="uploadError" role="alert" class="materials-error">{{ uploadError }}</p>
      <p class="sr-only" role="status">{{ announcement }}</p>
      <p v-if="!rows.length" class="materials-empty">В этом курсе пока нет материалов.</p>
      <div v-else class="materials-library">
        <ul class="materials-index" aria-label="Документы курса">
          <li v-for="row in rows" :key="row.id">
            <button type="button" :aria-pressed="selected === row.id" :disabled="uploading || editing || linking" @click="open(row.id)">
              <Icon name="file" />
              <span><strong>{{ row.document }}</strong><small v-if="row.section">{{ row.section }}</small></span>
            </button>
          </li>
        </ul>
        <article class="materials-reader" aria-label="Просмотр материала" aria-live="polite" :aria-busy="opening">
          <p v-if="opening" role="status">Открываем материал…</p>
          <div v-else-if="openError" class="materials-error" role="alert">
            <p>{{ openError }}</p>
            <button type="button" class="materials-secondary" @click="open(selected)">Повторить</button>
          </div>
          <template v-else-if="current">
            <header class="material-heading">
              <div><h2>{{ current.document }}</h2><p v-if="current.section">{{ current.section }}</p></div>
              <button v-if="current.version && !editing" ref="editButton" type="button" class="materials-secondary"
                aria-label="Редактировать Markdown" :disabled="uploading || linking" @click="beginEdit">
                <Icon name="pencil" />Редактировать
              </button>
            </header>
            <form v-if="editing" class="material-editor" aria-label="Редактор Markdown" @submit.prevent="save">
              <label for="materials-markdown">Текст Markdown</label>
              <textarea id="materials-markdown" ref="editor" :value="draft" :disabled="saving" rows="10" spellcheck="false"
                @input="draft = $event.target.value"></textarea>
              <p v-if="editError" role="alert" class="materials-error">{{ editError }}</p>
              <div class="material-edit-actions">
                <button type="submit" class="materials-action" :disabled="saving || !dirty || !draft.trim() || conflict">
                  {{ saving ? "Сохраняем…" : "Сохранить" }}
                </button>
                <button type="button" class="materials-secondary" :disabled="saving" @click="endEdit">Отмена</button>
                <button v-if="conflict" type="button" class="materials-secondary" @click="openLatest">Открыть актуальную версию</button>
              </div>
            </form>
            <AssistantReply v-else-if="current.version" class="material-text material-markdown" role="region"
              aria-label="Текст материала" :text="current.text" />
            <div v-else class="material-text" tabindex="0" aria-label="Текст материала">{{ current.text }}</div>
          </template>
          <p v-else class="materials-reader-hint">Выберите документ, чтобы прочитать его.</p>
        </article>
      </div>
    </template>
  </section>
</template>

<style scoped>
.course-materials {
  width: min(100%, 73rem); margin-inline: auto; padding: 1.6rem clamp(1rem, 3.4vw, 3rem) 2rem;
  min-height: 0; overflow: auto; color: var(--ink);
}
.course-materials h1 { margin: 0 0 1.65rem; font-size: clamp(1.7rem, 3vw, 2.45rem); line-height: 1.14; letter-spacing: -.035em; }
.materials-toolbar { display: flex; flex-wrap: wrap; align-items: end; gap: .75rem; }
.materials-course-field { display: grid; flex: 1 1 15rem; max-width: 24rem; gap: .3rem; min-width: 0; }
.materials-course-field label { font-weight: 630; }
.materials-course-field select, .materials-action, .materials-secondary {
  min-height: 44px; border: 1px solid var(--control-border); border-radius: var(--control-radius);
  padding: .5rem .85rem; font: inherit; color: inherit; background: var(--control-surface);
}
.materials-course-field select { width: 100%; }
.materials-link, .material-link-form { margin-block: .15rem 1rem; }
.material-link-form { display: grid; gap: .75rem; padding: 1rem; border: 1px solid var(--control-border); border-radius: var(--control-radius); }
.material-link-form .materials-course-field { max-width: 100%; }
.material-link-form p { margin: 0; overflow-wrap: anywhere; }
.materials-action { display: inline-flex; gap: .45rem; align-items: center; font-weight: 640; color: var(--on-accent); background: var(--accent); }
.materials-action:hover:not(:disabled) { filter: brightness(1.12); }
.materials-action .icon, .materials-secondary .icon { width: 1.15rem; height: 1.15rem; }
.material-heading { display: flex; flex-wrap: wrap; align-items: start; justify-content: space-between; gap: .75rem; }
.material-heading .materials-secondary { display: inline-flex; gap: .45rem; align-items: center; }
.material-editor { display: grid; gap: .6rem; margin-top: 1.15rem; }
.material-editor label { font-weight: 620; }
.material-editor textarea {
  display: block; width: 100%; min-height: 12rem; resize: vertical; padding: .8rem;
  border: 1px solid var(--control-border); border-radius: var(--control-radius);
  background: var(--control-surface); color: var(--ink); caret-color: var(--ink);
  font: .9rem/1.6 Consolas, "Liberation Mono", monospace;
}
.material-editor p { margin: 0; }
.material-edit-actions { display: flex; flex-wrap: wrap; gap: .55rem; }
.materials-secondary:hover { background: var(--control-hover); }
.materials-hint { margin: .55rem 0 1.5rem; color: var(--secondary); font-size: .9rem; }
.materials-empty { margin: 0; padding: 1.4rem 0; border-top: 1px solid var(--glass-divider); }
.materials-empty p { margin: 0 0 .85rem; }
.materials-error { color: var(--error-ink, var(--ink)); }
.materials-error p { margin: 0 0 .6rem; }
.materials-library {
  display: grid; grid-template-columns: minmax(12rem, 18rem) minmax(0, 1fr);
  border: 1px solid var(--glass-divider); border-radius: var(--panel-radius); background: var(--surface);
}
.materials-index { margin: 0; padding: .4rem; list-style: none; border-inline-end: 1px solid var(--glass-divider); }
.materials-index button {
  display: grid; grid-template-columns: 1.25rem minmax(0, 1fr); align-items: start; gap: .55rem;
  width: 100%; min-height: 44px; padding: .75rem .65rem; border: 0; border-radius: var(--control-radius);
  background: transparent; color: inherit; text-align: start; font: inherit; overflow-wrap: anywhere;
}
.materials-index button:hover { background: var(--control-hover); }
.materials-index button[aria-pressed="true"] { background: var(--user-fill); color: var(--accent); }
.materials-index .icon { width: 1.15rem; height: 1.15rem; margin-top: .12rem; }
.materials-index strong { display: block; font-weight: 620; }
.materials-index small { display: block; color: var(--secondary); margin-top: .18rem; }
.materials-reader { min-height: 16rem; padding: 1.25rem clamp(1rem, 3vw, 2rem); overflow-wrap: anywhere; }
.materials-reader h2 { margin: 0; font-size: clamp(1.2rem, 2.3vw, 1.55rem); line-height: 1.3; }
.materials-reader header p { margin: .3rem 0 0; color: var(--secondary); }
.materials-reader-hint { margin: 0; color: var(--secondary); }
.material-text { white-space: pre-wrap; max-inline-size: 70ch; margin-top: 1.15rem; line-height: 1.6; }
.material-markdown { white-space: normal; }
@media (max-width: 42rem) {
  .course-materials { padding-top: 1rem; }
  .materials-library { grid-template-columns: minmax(0, 1fr); }
  .materials-index { border-inline-end: 0; border-block-end: 1px solid var(--glass-divider); }
  .materials-reader { min-height: 8rem; }
}
</style>
