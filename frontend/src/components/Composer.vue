<script setup>
import { ref } from "vue";
import Icon from "./Icon.vue";

const props = defineProps({
  disabled: Boolean, showExample: Boolean, modelLabel: String, modelId: String,
  models: { type: Array, default: () => [] },
});
const emit = defineEmits(["send", "select-model", "import-schedule"]);
const draft = defineModel("draft", { type: String, default: "" });
const input = ref(null);
const example = "Что нужно сдать группе ИС-21 по SQL JOIN?";

function useExample() {
  if (draft.value.trim()) return;
  draft.value = example;
  input.value?.focus();
}

function submit() {
  if (props.disabled || !draft.value.trim()) return;
  emit("send", draft.value.trim());
  draft.value = "";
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
      rows="1" maxlength="2000" required @keydown.enter="enter"></textarea>
    <button type="button" class="attach-schedule" title="Прикрепить расписание" aria-label="Прикрепить расписание"
      aria-haspopup="dialog" :disabled="disabled" @click="emit('import-schedule')"><Icon name="paperclip" /></button>
    <select v-if="models.length" class="model-label model-select" aria-label="Модель ответа"
      :value="modelId" @change="emit('select-model', $event.target.value)">
      <option v-for="model in models" :key="model.id" :value="model.id" :disabled="model.disabled">{{ model.label }}</option>
    </select>
    <span v-else class="model-label">{{ modelLabel }}</span>
    <button type="submit" class="send-button" aria-label="Отправить сообщение" :disabled="disabled || !draft.trim()"><Icon name="send" /></button>
  </form>
  <div v-if="showExample" class="composer-example">
    <button :style="{ visibility: draft.trim() ? 'hidden' : 'visible' }" type="button" @click="useExample">
      <span>Например</span> {{ example }}
    </button>
  </div>
</template>

