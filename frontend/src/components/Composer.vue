<script setup>
import { computed, onBeforeUnmount, ref } from "vue";
import { attachmentTypes, fileError, preparePhoto } from "../calendar-proposal.js";
import { readSubmissionFile } from "../submission-file.js";
import ModelPicker from "./ModelPicker.vue";
import Icon from "./Icon.vue";

const props = defineProps({
  disabled: Boolean, showExample: Boolean, demo: Boolean,
  models: Array, modelId: String,
});
const emit = defineEmits(["send", "stop", "select-model"]);
const draft = defineModel("draft", { type: String, default: "" });
const attachment = defineModel("attachment", { default: null });
const fileInput = ref(null), fileProblem = ref("");
const preparing = ref(false);
let selection = 0;
onBeforeUnmount(() => { selection++; });
const input = ref(null);
const demoExamples = [
  { label: "Расписание пар", question: "Какие у меня занятия 2 декабря 2026 года?" },
  { label: "Задание для группы", question: "Что нужно сдать группе ИС-21 по SQL JOIN?" },
  { label: "Срок сдачи", question: "Когда сдать практику по SQL JOIN группе ИС-21?" },
];
const limit = 2000;
const length = computed(() => [...draft.value.trim()].length);
const nearLimit = computed(() => length.value >= limit - 200);
const canSend = computed(() => !preparing.value && (length.value || attachment.value) && length.value <= limit);

function focus() { input.value?.focus({ preventScroll: true }); }
defineExpose({ focus });

function useExample(question) {
  if (draft.value.trim()) return;
  draft.value = question;
  focus();
}

function submit() {
  if (props.disabled || !canSend.value) return;
  focus();
  emit("send", draft.value.trim());
}

async function attach(files) {
  if (!files?.length || props.disabled) return;
  const id = ++selection;
  const selected = Array.from(files);
  if (fileInput.value) fileInput.value.value = "";
  preparing.value = true;
  fileProblem.value = "";
  try {
    if (selected.length > 1) throw new Error("Можно приложить один файл за сообщение.");
    let [file] = selected;
    if (/\.sql$/iu.test(file.name)) {
      await readSubmissionFile(file);
    } else {
      try { file = await preparePhoto(file); }
      catch { throw new Error("Не удалось открыть изображение. Выберите другую копию."); }
      const problem = fileError(file);
      if (problem) throw new Error(problem);
    }
    if (id !== selection) return;
    attachment.value = file;
  } catch (error) {
    if (id === selection) fileProblem.value = error.message;
  } finally {
    if (id === selection) { preparing.value = false; focus(); }
  }
}

function drop(event) {
  if (!event.dataTransfer?.files.length) return;
  event.preventDefault();
  attach(event.dataTransfer.files);
}

function paste(event) {
  const clipboard = event.clipboardData;
  if (clipboard?.files.length) {
    event.preventDefault();
    attach(clipboard.files);
  } else {
    const text = clipboard?.getData("text/plain") || "";
    if (!attachment.value && [...text].length > limit) {
      event.preventDefault();
      attach([new File([text], "Вставленный текст.txt", { type: "text/plain" })]);
    }
  }
}

function enter(event) {
  if (event.shiftKey || event.isComposing) return;
  event.preventDefault();
  submit();
}
</script>

<template>
  <div v-if="attachment" class="attached-file">
    <Icon name="file" /><span :title="attachment.name">{{ attachment.name }}</span>
    <button type="button" aria-label="Убрать вложение" @click="attachment = null; fileProblem = ''; focus()"><Icon name="close" /></button>
  </div>
  <p v-if="fileProblem" class="attachment-error" role="alert">{{ fileProblem }}</p>
  <p v-else-if="preparing" class="composer-limit" role="status">Готовлю вложение…</p>
  <form id="chat-form" class="composer" data-opal-trail="composer" @submit.prevent="submit"
    @dragover="($event.dataTransfer?.types.includes('Files')) && $event.preventDefault()" @drop="drop">
    <label class="sr-only" for="chat-question">Сообщение ассистенту</label>
    <textarea id="chat-question" ref="input" v-model="draft"
      :placeholder="showExample ? 'Спросите о расписании или материалах курса…' : 'Продолжите разговор…'"
      rows="1" :required="!attachment" :aria-invalid="length > limit || undefined"
      :aria-describedby="nearLimit ? 'chat-length' : undefined" @paste="paste" @keydown.enter="enter"></textarea>
    <input ref="fileInput" hidden type="file" :accept="`${attachmentTypes},.sql`" @change="attach($event.target.files)">
    <button type="button" class="attach-schedule" title="Прикрепить файл" aria-label="Прикрепить файл"
      :disabled="disabled" @click="fileInput.click()"><Icon name="paperclip" /></button>
    <ModelPicker :models="models" :model-id="modelId" :disabled="disabled" @select="emit('select-model', $event)" />
    <button v-if="disabled" type="button" class="send-button" aria-label="Остановить ответ" title="Остановить ответ"
      @click="emit('stop')"><svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true"><rect x="4" y="4" width="12" height="12" rx="2" fill="currentColor" /></svg></button>
    <button v-else type="submit" class="send-button" aria-label="Отправить сообщение" :disabled="!canSend"><Icon name="send" /></button>
  </form>
  <p v-if="nearLimit" id="chat-length" class="composer-limit" :class="{ exceeded: length > limit }">
    {{ length }} из {{ limit }} символов<span v-if="length > limit">. Сократите сообщение, чтобы отправить.</span>
  </p>
  <span class="sr-only" role="status">{{ length > limit ? "Длина сообщения превышает 2000 символов." : "" }}</span>
  <div v-if="showExample && demo && !draft.trim() && !attachment" class="composer-example" role="group" aria-label="Примеры вопросов">
    <button v-for="example in demoExamples" :key="example.label" type="button" @click="useExample(example.question)">
      {{ example.label }}
    </button>
  </div>
</template>

<style scoped>
.attached-file { display: flex; align-items: center; gap: .45rem; width: fit-content; max-width: 100%; margin: 0 0 .45rem; padding: 0 .25rem 0 .65rem; border: 1px solid var(--stroke); border-radius: var(--control-radius); color: var(--ink); background: var(--control-surface); font-size: .9rem; }
.attached-file span { overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.attached-file .icon { width: 1rem; height: 1rem; flex: none; }
.attached-file button { display: grid; flex: none; place-items: center; width: 2rem; height: 2rem; padding: 0; border-radius: var(--control-radius); border: 0; background: transparent; color: var(--secondary); }
.attached-file button:hover { color: var(--ink); background: var(--control-hover); }
.attachment-error { margin: .25rem 0; color: var(--error); }
.composer-limit { margin: .35rem .4rem 0; color: var(--secondary); font-size: .9rem; }
.composer-limit.exceeded { color: var(--error); }
</style>

