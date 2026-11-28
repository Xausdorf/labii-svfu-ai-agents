<script setup>
import { computed, onBeforeUnmount, onMounted, ref, useId, watch } from "vue";

const props = defineProps({
  models: { type: Array, required: true },
  modelId: { type: String, default: "" },
  generate: { type: Function, required: true },
});
const emit = defineEmits(["ready", "close"]);
const headingId = useId();
const dialog = ref(null);
const topicField = ref(null);
const model = ref("");
const brief = ref("");
const busy = ref(false);
const error = ref("");
const isDemo = computed(() => model.value === "demo");
const canSubmit = computed(() => model.value && (isDemo.value || brief.value.trim()) && !busy.value);
const submitLabel = computed(() => {
  if (isDemo.value) return busy.value ? "Открываем…" : "Открыть пример";
  return busy.value ? "Готовим слайды…" : "Подготовить слайды";
});
let request;

watch(() => props.models.filter(item => !item.disabled).map(item => item.id), ids => {
  if (!ids.includes(model.value)) {
    model.value = [props.modelId, "demo", ...ids].find(id => ids.includes(id)) || "";
  }
}, { immediate: true });

onMounted(() => {
  dialog.value.showModal();
  if (window.matchMedia("(pointer: fine)").matches) topicField.value?.focus();
});
onBeforeUnmount(() => request?.abort());

function cancel() {
  request?.abort();
  dialog.value.close();
  emit("close");
}

async function submit() {
  if (!canSubmit.value) return;
  request = new AbortController();
  const { signal } = request;
  busy.value = true;
  error.value = "";
  try {
    const draft = await props.generate({ brief: isDemo.value ? "SQL JOIN" : brief.value.trim(), model: model.value }, signal);
    if (!signal.aborted) emit("ready", draft);
  } catch (cause) {
    if (!signal.aborted) error.value = cause?.message || "Не удалось подготовить слайды. Попробуйте ещё раз.";
  } finally {
    request = undefined;
    busy.value = false;
  }
}
</script>

<template>
  <dialog ref="dialog" class="presentation-brief glass-surface" :aria-labelledby="headingId" @cancel.prevent="cancel">
    <form @submit.prevent="submit">
      <h2 :id="headingId">Новая презентация</h2>
      <label>
        Модель
        <select v-model="model" data-presentation-model :disabled="busy || !model" @change="error = ''">
          <option v-if="!model" value="">Нет доступных моделей</option>
          <option v-for="item in models" :key="item.id" :value="item.id" :disabled="item.disabled">{{ item.label }}</option>
        </select>
      </label>
      <p v-if="isDemo" class="example-note">В деморежиме можно открыть и отредактировать готовую презентацию «SQL JOIN».</p>
      <label v-else>
        Тема или задание
        <textarea ref="topicField" v-model="brief" rows="4" maxlength="2000" data-presentation-brief :disabled="busy"
          placeholder="Например, объясни первокурсникам, как работают индексы в базе данных." required />
      </label>
      <p v-if="error" class="brief-error" role="alert">{{ error }}</p>
      <footer>
        <button type="button" @click="cancel">Отмена</button>
        <button class="primary" type="submit" data-generate-presentation :disabled="!canSubmit">
          {{ submitLabel }}
        </button>
      </footer>
    </form>
  </dialog>
</template>

<style scoped>
.presentation-brief {
  width: min(30rem, calc(100% - 2rem));
  max-height: calc(100dvh - 2rem);
  padding: clamp(1rem, 4vw, 1.5rem);
  overflow: auto;
  border-radius: var(--panel-radius);
  color: var(--ink);
}
.presentation-brief::backdrop { background: var(--scrim); }
form { display: grid; gap: 1rem; }
h2, p { margin: 0; }
h2 { font-size: 1.4rem; line-height: 1.2; font-weight: 620; }
label { display: grid; gap: .35rem; font-weight: 570; }
select, textarea {
  width: 100%; min-width: 0; min-height: 2.75rem; padding: .55rem .7rem;
  border: 1px solid var(--control-border); border-radius: var(--control-radius);
  background: var(--control-surface); color: var(--ink); font: inherit; font-weight: 400;
}
option { background: var(--surface); color: var(--ink); }
textarea { resize: vertical; line-height: 1.45; }
textarea::placeholder, .example-note { color: var(--secondary); }
.brief-error { color: var(--error); overflow-wrap: anywhere; }
footer { display: flex; gap: .5rem; flex-wrap: wrap; justify-content: flex-end; }
button {
  min-height: 2.75rem; padding: .45rem .85rem;
  border: 1px solid transparent; border-radius: var(--control-radius);
  color: var(--ink); background: transparent; font: inherit; font-weight: 570;
}
button:hover { background: var(--control-hover); }
.primary { color: var(--on-accent); background: var(--accent); }
.primary:hover:enabled { background: var(--button-hover); }
button:disabled { opacity: .65; cursor: default; }
@media (forced-colors: active) { button { border-color: ButtonText; } }
</style>
