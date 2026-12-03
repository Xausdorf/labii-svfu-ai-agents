<script setup>
import { computed, nextTick, ref, watch } from "vue";
import Icon from "./Icon.vue";
import { readSubmissionFile, submissionLimit } from "../submission-file.js";

const props = defineProps({
  assignment: { type: Object, required: true },
  reviews: { type: Array, required: true },
  sources: { type: Array, default: () => [] },
  models: { type: Array, required: true },
  model: String,
  incoming: Object,
  call: { type: Function, required: true },
});
const emit = defineEmits(["saved", "edit"]);
const submission = ref(props.incoming?.text || "");
const filename = ref(props.incoming?.filename || "");
const modelId = ref(props.models.some(entry => entry.id === props.model && !entry.disabled) ? props.model : props.models.find(entry => !entry.disabled)?.id);
const synthetic = ref(false);
const needsConsent = computed(() => props.models.some(model => model.id === modelId.value && model.requiresSyntheticWork));
watch([modelId, submission, filename], () => { synthetic.value = false; }, { flush: "sync" });
const activeReview = ref(null);
const pending = ref("");
const error = ref("");
const notice = ref("");
const report = ref(null);
const selectedLine = ref(null);
const reading = ref(false);
const savedVersion = ref("");

const lines = computed(() => activeReview.value?.text.split("\n") || []);
const points = computed(() => activeReview.value?.items.reduce((sum, item) => sum + (item.score ?? 0), 0) || 0);
const missing = computed(() => activeReview.value?.items.some(item => item.score === null));
const maximum = computed(() => activeReview.value?.criteria.reduce((sum, row) => sum + row.max, 0) || 0);
const changed = computed(() => activeReview.value
  ? JSON.stringify(activeReview.value) !== savedVersion.value
  : submission.value !== (props.incoming?.text || ""));
defineExpose({ changed });

async function run(action, operation) {
  if (pending.value) return;
  error.value = "";
  notice.value = "";
  pending.value = action;
  try { await operation(); }
  catch (problem) { error.value = problem.message; }
  finally { pending.value = ""; }
}

async function attach(event) {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file || reading.value) return;
  reading.value = true;
  try {
    const work = await readSubmissionFile(file);
    error.value = "";
    synthetic.value = false;
    submission.value = work.text;
    filename.value = work.filename;
  } catch (problem) {
    error.value = problem.message;
  } finally {
    reading.value = false;
  }
}

async function openReport(review) {
  activeReview.value = review;
  savedVersion.value = review.version ? JSON.stringify(review) : "";
  selectedLine.value = null;
  await nextTick();
  report.value?.focus();
}

function analyze() {
  if (!modelId.value || (needsConsent.value && !synthetic.value)) return;
  return run("analyze", async () => {
    const result = await props.call("analyze", {
      id: props.assignment.id, version: props.assignment.version, model: modelId.value,
      text: submission.value, filename: filename.value,
      ...(needsConsent.value ? { synthetic: true } : {}),
    });
    await openReport(result.review);
  });
}

function openSaved(id) {
  return run("open", async () => {
    const result = await props.call("get-review", { id, assignmentId: props.assignment.id });
    await openReport(result.review);
  });
}

function save() {
  return run("save", async () => {
    const result = await props.call("save-review", activeReview.value);
    activeReview.value = result.review;
    savedVersion.value = JSON.stringify(result.review);
    if (!props.incoming) {
      submission.value = "";
      filename.value = "";
    }
    notice.value = "Черновик отзыва сохранён.";
    emit("saved");
  });
}

function copy() {
  return run("copy", async () => {
    const review = activeReview.value;
    const remarks = review.items.map((item, index) => {
      const criterion = review.criteria[index];
      const score = item.score === null ? "балл определяет преподаватель" : item.score + " из " + criterion.max;
      const evidence = item.lines.length ? " (строки " + item.lines.join(", ") + ")" : "";
      return criterion.title + " — " + score + evidence + "\n" + item.comment;
    });
    if (!missing.value) remarks.push("Итого " + points.value + " из " + maximum.value);
    if (review.summary) remarks.push(review.summary);
    await navigator.clipboard.writeText(remarks.join("\n\n"));
    notice.value = "Отзыв скопирован.";
  });
}

async function goToLine(number) {
  selectedLine.value = number;
  await nextTick();
  document.getElementById("homework-line-" + number)?.focus();
}
function closeReport() {
  if (changed.value && !window.confirm("Выйти из отзыва без сохранения правок?")) return;
  activeReview.value = null;
}
</script>

<template>
  <section class="hw-review" aria-label="Проверка работы">
    <div v-if="error" class="hw-error" role="alert">{{ error }}</div>
    <p v-if="notice" class="hw-notice" role="status">{{ notice }}</p>
    <template v-if="!activeReview">
      <div v-if="reviews.length" class="hw-saved">
        <h2>Сохранённые отзывы</h2>
        <ul class="hw-saved-list">
          <li v-for="saved in reviews" :key="saved.id">
            <button type="button" class="hw-record" :disabled="Boolean(pending)" @click="openSaved(saved.id)">
              <Icon name="file" />
              <span><strong>{{ saved.filename || "Работа из текста" }}</strong><small>Версия задания {{ saved.assignmentVersion }}</small></span>
            </button>
          </li>
        </ul>
      </div>
      <form class="hw-panel hw-upload" @submit.prevent="analyze">
        <h2>Проверить работу</h2>
        <p class="hw-muted hw-version">{{ assignment.publicationId ? "Критерии публикации" : "Критерии из черновика" }}
          · версия {{ assignment.version }}</p>
        <template v-if="assignment.criteria.length">
          <p v-if="incoming?.label" class="hw-file-picked"><Icon name="file" />{{ incoming.label }}</p>
          <fieldset class="hw-fields" :disabled="Boolean(pending) || reading">
            <label class="hw-field">Текст работы
              <textarea v-model="submission" rows="8" :maxlength="submissionLimit" :readonly="Boolean(incoming?.label)" spellcheck="false" required
                placeholder="Вставьте ответ или загрузите файл .sql" />
            </label>
            <div class="hw-upload-controls">
              <label v-if="!incoming?.label" class="hw-field hw-file">Файл .sql
                <input type="file" accept=".sql" @change="attach" />
              </label>
              <label class="hw-field">Проверка
                <select v-model="modelId">
                  <option v-if="!modelId" disabled :value="undefined">Нет доступных моделей</option>
                  <option v-for="entry in models" :key="entry.id"
                    :value="entry.id" :disabled="entry.disabled">{{ entry.label }}</option>
                </select>
              </label>
            </div>
            <p v-if="filename" class="hw-file-picked"><Icon name="file" />{{ filename }}</p>
            <div v-if="needsConsent" class="hw-consent">
              <input id="hw-synthetic" v-model="synthetic" type="checkbox" aria-describedby="hw-review-recipient" required />
              <div><label for="hw-synthetic">Это синтетическая работа без персональных данных</label>
                <p id="hw-review-recipient" class="hw-muted">Текст работы и критерии будут отправлены в конкурсный API.</p>
              </div>
            </div>
            <div class="hw-actions"><button class="hw-button hw-primary" :disabled="!submission.trim() || !modelId || (needsConsent && !synthetic)">
              {{ pending === "analyze" ? "Проверяем…" : "Проверить работу" }}
            </button></div>
          </fieldset>
        </template>
        <p v-else class="hw-muted">Добавьте критерии к заданию, чтобы начать проверку.</p>
        <button v-if="!assignment.criteria.length" type="button" class="hw-button" @click="emit('edit')">К заданию</button>
      </form>
    </template>

    <template v-else>
      <div class="hw-review-head">
        <div><h2 ref="report" tabindex="-1">Черновик отзыва</h2><p class="hw-muted">Версия задания {{ activeReview.assignmentVersion }}</p></div>
        <button type="button" class="hw-button" :disabled="Boolean(pending)" @click="closeReport">К работам</button>
      </div>
      <div class="hw-review-grid">
        <section class="hw-panel hw-evidence" aria-labelledby="hw-submission">
          <h3 id="hw-submission">{{ activeReview.filename || "Текст работы" }}</h3>
          <ol class="hw-code">
            <li v-for="(line, index) in lines" :id="'homework-line-' + (index + 1)" :key="index"
              :class="{ 'hw-line-active': index + 1 === selectedLine }" tabindex="-1"><code>{{ line || " " }}</code></li>
          </ol>
        </section>
        <form class="hw-panel hw-feedback" @submit.prevent="save">
          <fieldset class="hw-fields" :disabled="Boolean(pending)">
            <legend>Оценка по критериям</legend>
            <div v-if="sources.length && activeReview.assignmentVersion === assignment.version" class="hw-source-list">
              <h3>Материалы задания</h3>
              <a v-for="source in sources" :key="source.id" :href="'/api/materials?source=' + encodeURIComponent(source.id)"
                target="_blank" rel="noopener">{{ source.section || source.document }} <small v-if="source.section">{{ source.document }}</small></a>
            </div>
            <div v-for="(item, index) in activeReview.items" :key="index" class="hw-feedback-item">
              <div class="hw-feedback-title">
                <h3>{{ activeReview.criteria[index].title }}</h3>
                <label class="hw-score-field"><span class="sr-only">Балл за {{ activeReview.criteria[index].title }}</span>
                  <input :value="item.score ?? ''" type="number" min="0" :max="activeReview.criteria[index].max"
                    @input="item.score = $event.target.value === '' ? null : $event.target.valueAsNumber" />
                  <span>из {{ activeReview.criteria[index].max }}</span>
                </label>
              </div>
              <div v-if="item.lines.length" class="hw-line-links" aria-label="Фрагменты работы">
                <button v-for="line in item.lines" :key="line" type="button" class="hw-text-action" @click="goToLine(line)">Строка {{ line }}</button>
              </div>
              <label class="hw-field"><span class="sr-only">Комментарий к критерию {{ activeReview.criteria[index].title }}</span>
                <textarea v-model="item.comment" rows="3" maxlength="1000" placeholder="Комментарий к критерию" />
              </label>
            </div>
            <label class="hw-field">Общий комментарий
              <textarea v-model="activeReview.summary" rows="3" maxlength="4000" />
            </label>
            <p class="hw-total">{{ missing ? "Баллы проставлены частично" : "Итого" }} <strong>{{ points }} из {{ maximum }}</strong></p>
            <div class="hw-actions">
              <button type="button" class="hw-button" @click="copy">Скопировать отзыв</button>
              <button type="submit" class="hw-button hw-primary">{{ pending === "save" ? "Сохраняем…" : "Сохранить отзыв" }}</button>
            </div>
          </fieldset>
        </form>
      </div>
    </template>
  </section>
</template>
