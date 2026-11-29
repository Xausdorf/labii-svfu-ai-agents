<script setup>
import { computed, ref } from "vue";
import Icon from "./Icon.vue";

const props = defineProps({
  disabled: Boolean, showExample: Boolean, modelLabel: String, modelId: String,
  models: { type: Array, default: () => [] },
});
const emit = defineEmits(["send", "stop", "select-model", "import-schedule"]);
const draft = defineModel("draft", { type: String, default: "" });
const input = ref(null);
const example = "Что нужно сдать группе ИС-21 по SQL JOIN?";
const limit = 2000;
const length = computed(() => [...draft.value.trim()].length);
const nearLimit = computed(() => length.value >= limit - 200);

function focus() { input.value?.focus({ preventScroll: true }); }
defineExpose({ focus });

function useExample() {
  if (draft.value.trim()) return;
  draft.value = example;
  focus();
}

function submit() {
  if (props.disabled || !length.value || length.value > limit) return;
  focus();
  emit("send", draft.value.trim());
}

function enter(event) {
  if (event.shiftKey || event.isComposing) return;
  event.preventDefault();
  submit();
}
</script>

<template>
  <form id="chat-form" class="composer" @submit.prevent="submit">
    <label class="sr-only" for="chat-question">Сообщение ассистенту</label>
    <textarea id="chat-question" ref="input" v-model="draft"
      :placeholder="showExample ? 'Спросите о расписании или материалах курса…' : 'Продолжите разговор…'"
      rows="1" required :aria-invalid="length > limit || undefined"
      :aria-describedby="nearLimit ? 'chat-length' : undefined" @keydown.enter="enter"></textarea>
    <button type="button" class="attach-schedule" title="Прикрепить расписание" aria-label="Прикрепить расписание"
      aria-haspopup="dialog" :disabled="disabled" @click="emit('import-schedule')"><Icon name="paperclip" /></button>
    <select v-if="models.length" class="model-label model-select" aria-label="Модель ответа"
      :value="modelId" :disabled="disabled" @change="emit('select-model', $event.target.value)">
      <option v-for="model in models" :key="model.id" :value="model.id" :disabled="model.disabled">{{ model.label }}</option>
    </select>
    <span v-else class="model-label">{{ modelLabel }}</span>
    <button v-if="disabled" type="button" class="send-button" aria-label="Остановить ответ" title="Остановить ответ"
      @click="emit('stop')"><svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true"><rect x="4" y="4" width="12" height="12" rx="2" fill="currentColor" /></svg></button>
    <button v-else type="submit" class="send-button" aria-label="Отправить сообщение" :disabled="!length || length > limit"><Icon name="send" /></button>
  </form>
  <p v-if="nearLimit" id="chat-length" class="composer-limit" :class="{ exceeded: length > limit }">
    {{ length }} из {{ limit }} символов<span v-if="length > limit">. Сократите сообщение, чтобы отправить.</span>
  </p>
  <span class="sr-only" role="status">{{ length > limit ? "Длина сообщения превышает 2000 символов." : "" }}</span>
  <div v-if="showExample" class="composer-example">
    <button :style="{ visibility: draft.trim() ? 'hidden' : 'visible' }" type="button" @click="useExample">
      <span>Например</span> {{ example }}
    </button>
  </div>
</template>

<style scoped>
.composer-limit { margin: .35rem .4rem 0; color: var(--secondary); font-size: .9rem; }
.composer-limit.exceeded { color: var(--error); }
.model-select:disabled { cursor: default; }
</style>

