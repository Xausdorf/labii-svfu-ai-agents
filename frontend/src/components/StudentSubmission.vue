<script setup>
import { nextTick, onMounted, onUnmounted, ref } from "vue";
import { readSubmissionFile, submissionLimit } from "../submission-file.js";

let token = "";
let generation = 0;
const assignment = ref(null);
const state = ref("loading");
const error = ref("");
const body = ref("");
const filename = ref("");
const busy = ref(false);
const result = ref(null);

async function call(action, fields = {}) {
  const response = await fetch("/api/submit/" + action, {
    method: "POST",
    credentials: "omit",
    cache: "no-store",
    referrerPolicy: "no-referrer",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token, ...fields }),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const problem = new Error(data?.error || "Сервис сейчас недоступен. Повторите попытку.");
    problem.status = response.status;
    throw problem;
  }
  return data;
}

async function start() {
  const active = ++generation;
  token = window.location.hash.slice(1);
  error.value = "";
  assignment.value = null;
  body.value = "";
  filename.value = "";
  busy.value = false;
  state.value = "loading";
  if (!/^[A-Za-z0-9_-]{43}$/u.test(token)) {
    state.value = "unavailable";
    return;
  }
  try {
    const data = await call("view");
    if (active !== generation) return;
    assignment.value = data.assignment;
    state.value = data.status;
  } catch (problem) {
    if (active !== generation) return;
    state.value = problem.status === 404 ? "unavailable" : "retry";
  }
}

async function attach(event) {
  const file = event.target.files[0];
  event.target.value = "";
  if (!file || busy.value) return;
  const active = generation;
  busy.value = true;
  error.value = "";
  try {
    const work = await readSubmissionFile(file);
    if (active !== generation) return;
    body.value = work.text;
    filename.value = work.filename;
  } catch (problem) {
    if (active === generation) error.value = problem.message;
  } finally {
    if (active === generation) busy.value = false;
  }
}

async function submit() {
  if (busy.value || !body.value.trim()) return;
  const active = generation;
  busy.value = true;
  error.value = "";
  try {
    const saved = await call("work", { text: body.value, filename: filename.value });
    if (active !== generation) return;
    state.value = saved.status;
    body.value = "";
    filename.value = "";
    await nextTick();
    result.value?.focus();
  } catch (problem) {
    if (active !== generation) return;
    if (problem.status === 404) state.value = "unavailable";
    else error.value = problem.status ? problem.message : "Связь прервалась. Повторите отправку, чтобы проверить результат.";
  } finally {
    if (active === generation) busy.value = false;
  }
}

function dueDate(value) {
  const [year, month, day] = value.slice(0, 10).split("-");
  return day + "." + month + "." + year + ", " + value.slice(11, 16) + " по Якутску";
}

onMounted(() => {
  window.addEventListener("hashchange", start);
  start();
});
onUnmounted(() => {
  generation++;
  window.removeEventListener("hashchange", start);
});
</script>

<template>
  <main class="student-page">
    <p v-if="state === 'loading'" class="student-loading" role="status">Открываем задание…</p>
    <template v-else-if="state === 'retry'">
      <h1>Не удалось открыть задание</h1>
      <p>Проверьте соединение и повторите попытку.</p>
      <button type="button" class="student-primary" @click="start">Повторить</button>
    </template>
    <template v-else-if="state === 'unavailable'">
      <h1>Ссылка недоступна</h1>
      <p>Уточните ссылку и срок сдачи у преподавателя.</p>
    </template>
    <template v-else-if="state === 'submitted'">
      <div class="student-received">
        <h1 ref="result" tabindex="-1">Работа сдана</h1>
        <p v-if="assignment?.title">{{ assignment.title }}</p>
      </div>
    </template>
    <template v-else-if="assignment">
      <header class="student-heading">
        <h1>{{ assignment.title }}</h1>
        <dl><dt>Срок сдачи</dt><dd><time :datetime="assignment.dueAt">{{ dueDate(assignment.dueAt) }}</time></dd></dl>
      </header>
      <section class="student-instructions" aria-labelledby="student-instructions">
        <h2 id="student-instructions">Условие задания</h2>
        <p class="student-body">{{ assignment.body }}</p>
        <h2>Формат сдачи</h2>
        <p>{{ assignment.format }}</p>
        <details v-if="assignment.criteria.length">
          <summary>Критерии оценки</summary>
          <dl class="student-rubric">
            <div v-for="(row, index) in assignment.criteria" :key="index"><dt>{{ row.title }}</dt><dd>{{ row.max }} балл.</dd></div>
          </dl>
        </details>
      </section>
      <form class="student-work" @submit.prevent="submit">
        <fieldset :disabled="busy">
          <legend>Ваша работа</legend>
          <label for="student-text">Текст работы</label>
          <textarea id="student-text" v-model="body" :maxlength="submissionLimit" rows="7"
            spellcheck="false" placeholder="Вставьте ответ или загрузите файл .sql" />
          <div class="student-upload">
            <label for="student-file">Файл .sql</label>
            <input id="student-file" type="file" accept=".sql" @change="attach" />
            <p v-if="filename" class="student-filename">{{ filename }} загружен</p>
          </div>
          <p v-if="error" class="student-error" role="alert">{{ error }}</p>
          <div class="student-actions">
            <p>По этой ссылке можно сдать одну работу.</p>
            <button type="submit" class="student-primary" :disabled="!body.trim()">{{ busy ? "Отправляем…" : "Сдать работу" }}</button>
          </div>
        </fieldset>
      </form>
    </template>
  </main>
</template>
