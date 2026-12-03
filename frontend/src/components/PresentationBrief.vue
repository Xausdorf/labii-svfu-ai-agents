<script setup>
import { computed, onMounted, ref, useId } from "vue";
import ModelPicker from "./ModelPicker.vue";

const props = defineProps({
  demo: Boolean, models: Array, modelId: String,
  subjects: { type: Array, required: true },
  subjectId: { type: String, default: null },
  createChat: { type: Function, required: true },
});
const emit = defineEmits(["close"]);
const headingId = useId();
const dialog = ref(null);
const topicField = ref(null);
const selectedSubject = ref(props.subjectId);
const brief = ref("");
const model = ref(props.modelId);
const busy = ref(false);
const error = ref("");
const canSubmit = computed(() => (props.demo || brief.value.trim()) && !busy.value);
const submitLabel = computed(() => {
  if (busy.value) return "Открываем чат…";
  return props.demo ? "Открыть пример" : "Подготовить слайды";
});
let request;

onMounted(() => {
  dialog.value.showModal();
  if (window.matchMedia("(pointer: fine)").matches) topicField.value?.focus();
});

function cancel() {
  if (busy.value) return;
  dialog.value.close();
  emit("close");
}

async function submit() {
  if (!canSubmit.value) return;
  busy.value = true;
  error.value = "";
  try {
    const fields = { brief: props.demo ? "SQL JOIN" : brief.value.trim(), subjectId: selectedSubject.value,
      ...(!props.demo && model.value ? { model: model.value } : {}) };
    const key = JSON.stringify(fields);
    if (request?.key !== key) request = { key, chatId: crypto.randomUUID() };
    await props.createChat({ ...fields, chatId: request.chatId });
  } catch (cause) {
    error.value = cause?.message || "Не удалось открыть чат презентации. Попробуйте ещё раз.";
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <dialog ref="dialog" class="presentation-brief glass-surface" :aria-labelledby="headingId" @cancel.prevent="cancel">
    <form :aria-busy="busy" @submit.prevent="submit">
      <h2 :id="headingId" class="deck-dialog-title">Новая презентация</h2>
      <label v-if="subjects.length" class="select-field">
        Предмет
        <select v-model="selectedSubject" class="choice-select" data-presentation-subject :disabled="busy" @change="error = ''">
          <option :value="null">Без предмета</option>
          <option v-for="subject in subjects" :key="subject.id" :value="subject.id">{{ subject.name }}</option>
        </select>
      </label>
      <label v-if="!demo && models?.length > 1" class="select-field">
        Модель
        <ModelPicker field :model-id="model" :models="models" :disabled="busy" @select="model = $event; error = ''" />
      </label>
      <p v-else-if="!demo && models?.length === 1" class="fixed-model">{{ models[0].label }}</p>
      <p v-if="demo" class="example-note">В деморежиме можно открыть и отредактировать готовую презентацию «SQL JOIN».</p>
      <label v-else>
        Тема или задание
        <textarea ref="topicField" v-model="brief" rows="4" maxlength="2000" data-presentation-brief :disabled="busy"
          placeholder="Например, объясни первокурсникам, как работают индексы в базе данных." required />
      </label>
      <p v-if="error" class="brief-error" role="alert">{{ error }}</p>
      <footer>
        <button type="button" class="deck-action deck-action--quiet" :disabled="busy" @click="cancel">Отмена</button>
        <button class="deck-action deck-action--primary" type="submit" data-generate-presentation :disabled="!canSubmit">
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
  padding: clamp(1.25rem, 4vw, 2rem);
  overflow: auto;
  border-radius: var(--panel-radius);
  color: var(--ink);
}
.presentation-brief::backdrop { background: var(--scrim); }
@media (prefers-reduced-transparency: no-preference) and (prefers-contrast: no-preference) and (forced-colors: none) {
  :root:not([data-low-vision]) .presentation-brief::backdrop {
    -webkit-backdrop-filter: blur(4px); backdrop-filter: blur(4px);
  }
}
form { display: grid; gap: 1.15rem; container-type: inline-size; }
p { margin: 0; }
label { display: grid; grid-template-columns: minmax(0, 1fr); gap: .4rem; font-size: .925rem; font-weight: 500; }
select, textarea {
  width: 100%; min-width: 0; min-height: 2.94rem; padding: .65rem .85rem;
  border: 1px solid var(--control-border); border-radius: var(--control-radius);
  background: var(--control-surface); color: var(--ink); caret-color: var(--accent);
  box-shadow: var(--control-light); font: inherit; font-size: 1rem; font-weight: 400; line-height: 1.45;
}
.select-field select {
  grid-area: 2 / 1; appearance: none; padding-inline-end: 2.6rem; cursor: pointer; text-overflow: ellipsis;
}
.select-field::after {
  content: ""; grid-area: 2 / 1; place-self: center end; margin-inline-end: 1.1rem; pointer-events: none;
  width: .48rem; height: .48rem; border: solid var(--secondary); border-width: 0 1.6px 1.6px 0;
  transform: translateY(-.1rem) rotate(45deg);
}
.select-field select:hover:enabled { background: var(--control-hover); }
.select-field select:disabled { cursor: default; }
select:focus-visible, textarea:focus-visible { border-color: var(--focus); }
@supports (appearance: base-select) {
  .select-field select { appearance: base-select; }
  select::picker-icon { display: none; }
  select::picker(select) { inline-size: anchor-size(width); }
}
textarea {
  min-height: 6.5rem; max-height: max(6.5rem, min(15rem, 40dvh));
  resize: none; field-sizing: content; overflow-y: auto;
}
textarea::placeholder, .example-note, .fixed-model { color: var(--secondary); }
.brief-error { color: var(--error); overflow-wrap: anywhere; }
footer { display: flex; gap: .55rem; flex-wrap: wrap; justify-content: flex-end; margin-top: .2rem; }
.deck-action--quiet { color: var(--secondary); }
.deck-action--primary:disabled {
  opacity: 1; box-shadow: none; color: var(--disabled-ink); background: var(--disabled-fill); border-color: transparent;
}
@container (max-width: 17.5rem) {
  footer { display: grid; grid-template-columns: 1fr; }
}
@media (forced-colors: active) {
  .deck-action--primary:disabled { border-color: GrayText; color: GrayText; }
}
</style>
