<script>
// A chat can keep generating while its panel is unmounted.
const inFlight = new WeakMap();
</script>

<script setup>
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { selectedModel, routeModel } from "../chat-models.js";
import { assistantMessage, emptyAnswer } from "../chat-messages.js";
import { encodeFile } from "../calendar-proposal.js";
import AssistantReply from "./AssistantReply.vue";
import CopyReply from "./CopyReply.vue";
import Composer from "./Composer.vue";
import CalendarProposalDialog from "./CalendarProposalDialog.vue";
import HomeworkPublication from "./HomeworkPublication.vue";
import Icon from "./Icon.vue";

const props = defineProps({
  request: { type: Function, required: true },
  persist: { type: Function, required: true },
  chat: { type: Object, required: true },
  day: String,
  directory: Object,
  courses: { type: Array, default: () => [] },
  profile: Object,
  applyCalendar: Function,
});
const emit = defineEmits(["login", "select-model", "open-homework", "review-homework"]);
const modelId = computed(() => selectedModel(props.directory, props.chat.modelId));
const messages = computed(() => props.chat.messages);
const busy = computed(() => props.chat.busy);
const scroll = ref();
const composer = ref(null);
const proposal = ref(null);
const publication = ref(null);
const previewLoading = ref(false);
const previewError = ref(null);
let opener;

function showProposal(message) {
  if (!props.profile || proposal.value) return;
  opener = document.activeElement;
  proposal.value = { message };
}
async function closeProposal() {
  proposal.value = null;
  await nextTick();
  if (opener?.isConnected) opener.focus({ preventScroll: true });
  else document.querySelector("#chat-question")?.focus({ preventScroll: true });
}
function applied(result) {
  const target = proposal.value?.message;
  const summary = "Сохранено изменений: " + result.applied + "."
    + (result.skipped ? " Уже учтено в расписании: " + result.skipped + "." : "");
  delete target.calendarChanges;
  target.text = summary;
  props.persist(props.chat);
  closeProposal();
  scrollToReply();
}

function homeworkCall(action, data) {
  return props.request("/api/homework/" + action, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Account-Id": props.profile.id },
    body: JSON.stringify(data),
  });
}

function published(assignment, message = publication.value?.message) {
  delete message.homeworkPreviewVersion;
  message.text = "Задание опубликовано для " + assignment.group + ".";
  props.persist(props.chat);
  publication.value = null;
  nextTick(() => composer.value?.focus?.());
}

function cancelHomeworkPreview(_assignment, error) {
  if (error) previewError.value = { message: publication.value.message, text: error };
  publication.value = null;
}

async function showHomeworkPreview(message) {
  if (previewLoading.value || publication.value) return;
  previewError.value = null;
  previewLoading.value = true;
  try {
    const preview = await homeworkCall("preview", { id: message.homeworkId, version: message.homeworkPreviewVersion });
    if (preview.token) publication.value = { preview, message };
    else published(preview.assignment, message);
  } catch (problem) {
    previewError.value = { message, text: problem.message };
  } finally {
    previewLoading.value = false;
  }
}

function normalized(text) {
  return text.trim().toLowerCase().replace(/[–‑]/g, "-")
    .replace(/^(?:для\s+)?(?:групп[аы]\s+)?/u, "").replace(/[.!?]$/, "");
}

async function scrollToReply() {
  await nextTick();
  if (scroll.value) scroll.value.scrollTop = scroll.value.scrollHeight;
}
onMounted(scrollToReply);

watch(busy, async (pending, previous) => {
  const pane = scroll.value;
  if (pending || !previous || !pane || pane.scrollHeight - pane.clientHeight - pane.scrollTop >= 32) return;
  await nextTick();
  if (pane !== scroll.value) return;
  const reply = pane.querySelector("article:last-of-type");
  if (reply) pane.scrollTop += reply.getBoundingClientRect().top - pane.getBoundingClientRect().top - 12;
});

async function ask(text, selectedGroup, homeworkOption) {
  const chat = props.chat;
  const choice = selectedGroup || homeworkOption;
  const file = !choice && chat.draftFile;
  if (props.profile?.guest || chat.busy || (!text.trim() && !file)) return;
  if (choice) composer.value?.focus?.();
  const last = chat.messages.at(-1);
  if (!file && !choice && last?.stopped && last.request
    && selectedModel(props.directory, last.request.model) === modelId.value
    && (!last.request.attachmentName || chat.retryFile)
    && last.request.day === props.day && last.request.subjectId === (chat.subjectId ?? null)
    && chat.messages.at(-2)?.text === text) return retry();
  const reply = normalized(text);
  const matchingCourse = props.courses.find(c => [c.group, c.name].some(value => value && normalized(value) === reply));
  const attachmentId = !file && (last?.attachmentId || last?.request?.attachmentId);
  const group = !file && !attachmentId && !last?.calendarClarification && (selectedGroup || last?.choices?.find(choice => normalized(choice) === reply)
    || (!props.profile?.demo && last?.question && matchingCourse?.group));
  const question = ((group || homeworkOption) && typeof last?.question === "string" && last.question) || text;
  const day = ((group || homeworkOption || last?.calendarClarification) && last?.day) || props.day;
  const slides = /(?:\bpptx\b|слайд|презентаци)/iu.test(question);
  const history = chat.messages.filter((m, i, all) => m.role !== "service" && all[i + 1]?.role !== "service")
    .slice(-6).map(({ role, text }, i, all) => ({
      role, content: text.slice(0, slides && i === all.length - 1 && role === "assistant" ? 1500 : 500),
    }));

  if (modelId.value) chat.modelId = modelId.value;
  const payload = routeModel({ question, group: group || undefined, day, history, subjectId: chat.subjectId ?? null, sentAt: Date.now(),
    homeworkRequestId: crypto.randomUUID(), homeworkId: chat.messages.findLast(message => message.homeworkId)?.homeworkId,
    ...(homeworkOption ? { homeworkLesson: homeworkOption.lesson, homeworkSource: homeworkOption.source } : {}),
    chatId: chat.id, ...(file ? { attachmentName: file.name } : attachmentId ? { attachmentId } : {}) }, props.directory, chat.modelId);
  chat.messages.push({ role: "user", text: text || file.name, ...(file ? { attachmentName: file.name } : {}), pending: payload });
  chat.retryFile = file || null;
  if (!choice) { chat.draft = ""; chat.draftFile = null; }
  scrollToReply();
  await send(chat, payload);
}

function retry() {
  const chat = props.chat;
  const last = chat.messages.at(-1);
  if (props.profile?.guest || chat.busy || last?.role !== "service" || typeof last.request?.question !== "string"
      || (last.request.attachmentName && !chat.retryFile)) return;
  composer.value?.focus?.();
  if (last.stopped && chat.draft === chat.messages.at(-2)?.text) chat.draft = "";
  // Preserve the context of a legacy request on all subsequent attempts.
  const payload = routeModel(last.request, props.directory, chat.modelId);
  if (payload.subjectId === undefined) payload.subjectId = chat.subjectId ?? null;
  if (payload.sentAt === undefined) payload.sentAt = Date.now();
  return send(chat, payload, chat.messages.length - 1);
}

function stop() {
  composer.value?.focus?.();
  inFlight.get(props.chat)?.abort();
}

async function send(chat, payload, replaceAt = chat.messages.length) {
  const { persist, request } = props;
  const controller = new AbortController();
  inFlight.set(chat, controller);
  chat.busy = true;
  persist(chat);
  const userMessage = chat.messages[replaceAt - 1];
  function finish(message) {
    if (inFlight.get(chat) !== controller) return;
    inFlight.delete(chat);
    if (userMessage?.role === "user") delete userMessage.pending;
    chat.messages.splice(replaceAt, 1, message);
    chat.busy = false;
    persist(chat);
  }
  controller.signal.addEventListener("abort", () => {
    if (!chat.draft && userMessage?.role === "user") chat.draft = payload.question;
    finish({ role: "service", text: "Ответ остановлен.", request: payload, stopped: true });
  }, { once: true });
  try {
    const headers = { "Content-Type": "application/json" };
    if (props.profile) headers["X-Account-Id"] = props.profile.id;
    const { attachmentName, ...body } = payload;
    if (attachmentName) {
      body.attachment = { filename: attachmentName, content: await encodeFile(chat.retryFile) };
      if (controller.signal.aborted) return;
    }
    const result = await request("/api/ask", { method: "POST", headers, body: JSON.stringify(body), signal: controller.signal });
    if (typeof result?.answer !== "string" || !result.answer.trim()) throw new Error(emptyAnswer);
    if (controller.signal.aborted) return;
    chat.retryFile = null;
    finish(assistantMessage(result.answer, result.sources, result.choices, payload.question, payload.day, result.presentation, result));
  } catch (error) {
    finish({ role: "service", text: error?.message || "Не удалось получить ответ.",
      ...(error?.code === "attachment_expired" ? {} : { request: payload }) });
  }
}
</script>

<template>
  <section id="view-assistant" class="chat-panel" :class="{ 'is-empty': !messages.length }" aria-label="Чат с ассистентом">
    <slot name="presentations" :compact="Boolean(messages.length)" />
    <div id="chat-log" ref="scroll" class="chat-scroll">
      <div v-if="!messages.length" id="chat-welcome" class="chat-welcome">
        <h1>{{ profile?.guest ? "Войдите, чтобы начать чат" : "Чем помочь с занятием?" }}</h1>
      </div>
      <h1 v-else class="sr-only">Чат с ассистентом</h1>
      <div :class="{ messages: messages.length > 0 }" role="log" aria-label="Сообщения">
        <article v-for="(message, index) in messages" :key="index" class="chat-message" :class="message.role"
          v-show="!(busy && message.role === 'service' && index === messages.length - 1)">
          <template v-if="message.role === 'service'">
            <p :class="message.stopped ? 'request-status' : 'request-error'">{{ message.text }}</p>
            <button v-if="!profile?.guest && index === messages.length - 1 && typeof message.request?.question === 'string' && (!message.request.attachmentName || chat.retryFile)" type="button"
              class="choice-button retry-button" :disabled="busy" @click="retry">Повторить вопрос</button>
            <p v-else-if="index === messages.length - 1 && message.request?.attachmentName" class="request-status">Прикрепите файл «{{ message.request.attachmentName }}» повторно.</p>
          </template>
          <template v-else>
            <span class="message-author sr-only">{{ message.role === "user" ? "Вы" : "Ассистент" }}</span>
            <AssistantReply v-if="message.role === 'assistant'" :text="message.text" />
            <template v-else>
              <span v-if="message.attachmentName" class="sent-file"><Icon name="file" />{{ message.attachmentName }}</span>
              <div v-if="message.text !== message.attachmentName" class="message-body">{{ message.text }}</div>
            </template>
          </template>
          <a v-if="message.presentation" :href="message.presentation" class="choice-button presentation-download" download>
            <Icon name="file" /> Скачать презентацию PPTX
          </a>
          <div v-if="message.sources?.length" class="message-sources">
            <h2 class="sources-heading">Источники</h2>
            <details v-for="source in message.sources" :key="source.source_id" class="source-detail">
              <summary><Icon name="file" /><span>{{ source.document }}<span v-if="source.section" class="source-section"> · {{ source.section }}</span></span></summary>
              <p>{{ source.text }}</p>
              <a v-if="typeof source.source_id === 'string' && source.source_id" class="source-link"
                :href="'/api/materials?source=' + encodeURIComponent(source.source_id)"
                target="_blank" rel="noopener">Открыть раздел<span class="sr-only"> «{{ source.section || source.document }}» в новой вкладке</span></a>
            </details>
          </div>
          <div v-if="!profile?.guest && message.homeworkOptions?.length && index === messages.length - 1" class="message-choices">
            <button v-for="option in message.homeworkOptions" :key="option.source || option.lesson" type="button"
              class="choice-button" :disabled="busy" @click="ask(option.label, option.group, option)">{{ option.label }}</button>
          </div>
          <div v-else-if="!profile?.guest && message.choices?.length && index === messages.length - 1" class="message-choices">
            <button v-for="group in message.choices" :key="group" type="button" class="choice-button"
              @click="ask(group, group)">{{ group }}</button>
          </div>
          <div v-if="!profile?.guest && message.homeworkId" class="message-choices">
            <button v-if="message.homeworkPreviewVersion" type="button" class="choice-button"
              aria-haspopup="dialog" :disabled="busy || previewLoading" @click="showHomeworkPreview(message)">Предпросмотр публикации</button>
            <button type="button" class="choice-button" @click="emit('open-homework', message.homeworkId)">Открыть задание</button>
            <button type="button" class="choice-button" @click="emit('review-homework', message.homeworkId)">Проверить работу</button>
          </div>
          <p v-if="previewError?.message === message" class="request-error" role="alert">{{ previewError.text }}</p>
          <button v-if="profile && !profile.guest && message.calendarChanges?.length" class="choice-button" type="button"
            aria-haspopup="dialog" :disabled="busy" @click="showProposal(message)">Проверить изменения</button>
          <CopyReply v-if="message.role === 'assistant'" :text="message.text" />
        </article>
        <p v-if="busy" class="chat-pending">Готовлю ответ…</p>
      </div>
    </div>
    <div class="composer-dock">
      <button v-if="profile?.guest" type="button" class="chat-sign-in" @click="emit('login')">{{ messages.length ? "Войти, чтобы продолжить" : "Войти" }}</button>
      <Composer v-else ref="composer" :disabled="busy" :show-example="!messages.length" :demo="profile?.demo"
        :models="directory?.models" :model-id="modelId" @select-model="emit('select-model', $event)" :draft="chat.draft" @update:draft="chat.draft = $event"
        :attachment="chat.draftFile" @update:attachment="chat.draftFile = $event"
        @send="ask" @stop="stop" />
    </div>
    <CalendarProposalDialog v-if="proposal && profile" :profile="profile" :changes="proposal.message?.calendarChanges"
      :model-id="modelId" :apply="applyCalendar" :request="request" @close="closeProposal" @applied="applied" />
    <HomeworkPublication v-if="publication" :preview="publication.preview" :call="homeworkCall"
      cancel-label="Вернуться к чату" @cancelled="cancelHomeworkPreview" @published="published" />
  </section>
</template>

<style scoped>
.request-error { color: var(--error); }
.request-status { color: var(--secondary); }
.source-link { display: inline-block; padding-block: .35rem; color: var(--accent); text-underline-offset: .15em; }
.retry-button { margin-block-start: .45rem; }
.sent-file { display: flex; align-items: center; gap: .45rem; font-size: .9rem; overflow-wrap: anywhere; }
.sent-file .icon { width: 1rem; height: 1rem; flex: none; }
.sent-file + .message-body { margin-block-start: .35rem; }
.presentation-download { display: inline-flex; align-items: center; gap: .45rem; margin-block: .65rem; text-decoration: none; }
.presentation-download svg { width: 1rem; height: 1rem; }
</style>
