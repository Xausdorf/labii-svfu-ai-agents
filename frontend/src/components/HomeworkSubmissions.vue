<script setup>
import { nextTick, onMounted, ref } from "vue";
import Icon from "./Icon.vue";

const props = defineProps({
  assignment: { type: Object, required: true },
  call: { type: Function, required: true },
});
const emit = defineEmits(["review"]);
const links = ref([]);
const loading = ref(true);
const error = ref("");
const pending = ref("");
const label = ref("");
const issued = ref(null);
const linkInput = ref(null);
const notice = ref("");
const statusLabel = { waiting: "Ожидает сдачи", submitted: "Сдано", expired: "Срок истёк", revoked: "Отозвана" };

async function load() {
  error.value = "";
  loading.value = true;
  try {
    links.value = (await props.call("links", { id: props.assignment.id })).links;
  } catch (problem) {
    error.value = problem.message;
  } finally { loading.value = false; }
}

async function run(action, operation) {
  if (pending.value) return;
  pending.value = action;
  error.value = "";
  notice.value = "";
  try { await operation(); }
  catch (problem) { error.value = problem.message; }
  finally { pending.value = ""; }
}

function issue() {
  return run("issue", async () => {
    const { link, token } = await props.call("create-link", { id: props.assignment.id, label: label.value });
    links.value.unshift(link);
    const url = new URL("/submit/", window.location.origin);
    url.hash = token;
    issued.value = { id: link.id, label: link.label, url: url.href };
    label.value = "";
    await nextTick();
    linkInput.value?.focus();
    linkInput.value?.select();
  });
}

function copy() {
  return run("copy", async () => {
    await navigator.clipboard.writeText(issued.value.url);
    notice.value = "Ссылка скопирована.";
  });
}

function revoke(link) {
  return run(link.id, async () => {
    const result = await props.call("revoke-link", { id: props.assignment.id, linkId: link.id });
    links.value = links.value.map(item => item.id === link.id ? result.link : item);
    if (issued.value?.id === link.id) issued.value = null;
    notice.value = "Ссылка отозвана.";
  });
}

function review(link) {
  return run(link.id, async () => {
    const result = await props.call("submission", { id: props.assignment.id, linkId: link.id });
    emit("review", result.submission);
  });
}

function formattedDate(value) {
  return new Intl.DateTimeFormat("ru-RU", {
    timeZone: "Asia/Yakutsk", dateStyle: "short", timeStyle: "short",
  }).format(new Date(value));
}

onMounted(load);
</script>

<template>
  <section class="hw-submissions" aria-labelledby="hw-submission-tools">
    <div v-if="error" class="hw-error" role="alert">{{ error }}</div>
    <p v-if="notice" class="hw-notice" role="status">{{ notice }}</p>
    <form class="hw-panel hw-link-form" @submit.prevent="issue">
      <h2 id="hw-submission-tools">Выдать ссылку студенту</h2>
      <p class="hw-muted">По ссылке можно сдать одну работу до срока задания.</p>
      <div class="hw-link-fields">
        <label class="hw-field">Кому выдать ссылку
          <input v-model="label" maxlength="100" placeholder="Например, ИС-21-03" required />
        </label>
        <button type="submit" class="hw-button hw-primary" :disabled="loading || Boolean(pending) || !label.trim()">
          {{ pending === "issue" ? "Создаём…" : "Создать ссылку" }}
        </button>
      </div>
      <div v-if="issued" class="hw-issued">
        <label class="hw-field">Ссылка для {{ issued.label }}
          <input ref="linkInput" :value="issued.url" readonly spellcheck="false" />
        </label>
        <div class="hw-link-fields">
          <p class="hw-muted">Скопируйте ссылку сейчас и передайте только этому студенту.</p>
          <button type="button" class="hw-button" :disabled="Boolean(pending)" @click="copy"><Icon name="copy" />Скопировать ссылку</button>
        </div>
      </div>
    </form>

    <header class="hw-submitted-heading">
      <h2>Выданные ссылки и работы</h2>
      <button type="button" class="hw-button" :disabled="loading || Boolean(pending)" @click="load">Обновить</button>
    </header>
    <p v-if="loading" class="hw-muted" role="status">Загружаем…</p>
    <p v-else-if="!links.length && !error" class="hw-muted">Здесь появятся выданные ссылки и сданные работы.</p>
    <ul v-else-if="links.length" class="hw-list hw-link-list">
      <li v-for="link in links" :key="link.id">
        <div class="hw-link-row">
          <span>
            <strong>{{ link.label }}</strong>
            <small v-if="link.submittedAt">{{ formattedDate(link.submittedAt) }} по Якутску</small>
          </span>
          <span class="hw-status" :class="{ 'is-published': link.status === 'submitted' }">{{ statusLabel[link.status] }}</span>
          <button v-if="link.status === 'submitted'" type="button" class="hw-button" :disabled="Boolean(pending)" @click="review(link)">Открыть работу</button>
          <button v-else-if="link.status === 'waiting'" type="button" class="hw-text-action" :disabled="Boolean(pending)"
            :aria-label="'Отозвать ссылку для ' + link.label" @click="revoke(link)">Отозвать</button>
        </div>
      </li>
    </ul>
  </section>
</template>
