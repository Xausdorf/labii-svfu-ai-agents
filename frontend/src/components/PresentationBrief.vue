<script setup>
import { computed, onMounted, ref, useId, watch } from "vue";

const props = defineProps({
  models: { type: Array, required: true },
  modelId: { type: String, default: "" },
  subjects: { type: Array, required: true },
  subjectId: { type: String, default: null },
  createChat: { type: Function, required: true },
});
const emit = defineEmits(["close"]);
const headingId = useId();
const dialog = ref(null);
const topicField = ref(null);
const model = ref("");
const selectedSubject = ref(props.subjectId);
const brief = ref("");
const busy = ref(false);
const error = ref("");
const isDemo = computed(() => model.value === "demo");
const canSubmit = computed(() => model.value && (isDemo.value || brief.value.trim()) && !busy.value);
const submitLabel = computed(() => {
  if (busy.value) return "Открываем чат…";
  return isDemo.value ? "Открыть пример" : "Подготовить слайды";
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
    const fields = { brief: isDemo.value ? "SQL JOIN" : brief.value.trim(), model: model.value, subjectId: selectedSubject.value };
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
    <form @submit.prevent="submit">
      <h2 :id="headingId" class="deck-dialog-title">Новая презентация</h2>
      <label v-if="subjects.length">
        Предмет
        <select v-model="selectedSubject" data-presentation-subject :disabled="busy" @change="error = ''">
          <option :value="null">Без предмета</option>
          <option v-for="subject in subjects" :key="subject.id" :value="subject.id">{{ subject.name }}</option>
        </select>
      </label>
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
        <button type="button" class="deck-action" :disabled="busy" @click="cancel">Отмена</button>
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
form { display: grid; gap: 1.15rem; }
p { margin: 0; }
label { display: grid; gap: .4rem; font-size: .925rem; font-weight: 500; }
select, textarea {
  width: 100%; min-width: 0; min-height: 2.94rem; padding: .6rem .8rem;
  border: 1px solid var(--control-border); border-radius: .82rem;
  background: var(--control-surface); color: var(--ink); caret-color: var(--accent);
  box-shadow: var(--control-light); font: inherit; font-size: 1rem; font-weight: 400;
}
option { background: var(--surface); color: var(--ink); }
textarea { resize: vertical; line-height: 1.45; }
textarea::placeholder, .example-note { color: var(--secondary); }
.brief-error { color: var(--error); overflow-wrap: anywhere; }
footer { display: flex; gap: .55rem; flex-wrap: wrap; justify-content: flex-end; margin-top: .2rem; }
</style>
