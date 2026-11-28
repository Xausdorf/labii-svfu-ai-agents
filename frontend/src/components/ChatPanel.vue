<script setup>
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { assistantMessage, emptyAnswer } from "../chat-messages.js";
import AssistantReply from "./AssistantReply.vue";
import CopyReply from "./CopyReply.vue";
import Composer from "./Composer.vue";
import CalendarProposalDialog from "./CalendarProposalDialog.vue";
import Icon from "./Icon.vue";

const props = defineProps({
  request: { type: Function, required: true },
  persist: { type: Function, required: true },
  chat: { type: Object, required: true },
  models: { type: Array, default: () => [] },
  day: String,
  mode: String,
  modelLabel: String,
  courses: { type: Array, default: () => [] },
  profile: Object,
  applyCalendar: Function,
});
const emit = defineEmits(["select-model"]);
const messages = computed(() => props.chat.messages);
const busy = computed(() => props.chat.busy);
const scroll = ref();
const proposal = ref(null);
let opener;

function showProposal(message = null) {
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
  if (target) {
    delete target.calendarChanges;
    target.text = summary;
  } else {
    props.chat.messages.push({ role: "user", text: "Импорт расписания" }, { role: "assistant", text: summary });
  }
  props.persist(props.chat);
  closeProposal();
  scrollToReply();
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

async function ask(text, selectedGroup) {
  const chat = props.chat;
  if (chat.busy || !text.trim()) return;
  const model = chat.modelId;
  const local = model ? model !== "demo" : props.mode === "local";
  const last = chat.messages.at(-1);
  const reply = normalized(text);
  const matchingCourse = props.courses.find(c => [c.group, c.name].some(value => value && normalized(value) === reply));
  const group = !last?.calendarClarification && (selectedGroup || last?.choices?.find(choice => normalized(choice) === reply)
    || (local && last?.question && matchingCourse?.group));
  const question = (group && typeof last?.question === "string" && last.question) || text;
  const day = ((group || last?.calendarClarification) && last?.day) || props.day;
  const slides = /(?:\bpptx\b|слайд|презентаци)/iu.test(question);
  const history = chat.messages.filter((m, i, all) => m.role !== "service" && all[i + 1]?.role !== "service")
    .slice(-6).map(({ role, text }, i, all) => ({
      role, content: text.slice(0, slides && i === all.length - 1 && role === "assistant" ? 1500 : 500),
    }));

  const payload = { question, group: group || undefined, day, model, history, subjectId: chat.subjectId ?? null, sentAt: Date.now() };
  chat.messages.push({ role: "user", text, pending: payload });
  if (!selectedGroup) chat.draft = "";
  scrollToReply();
  await send(chat, payload);
}

function retry() {
  const chat = props.chat;
  const last = chat.messages.at(-1);
  if (chat.busy || last?.role !== "service" || typeof last.request?.question !== "string") return;
  // Preserve the context of a legacy request on all subsequent attempts.
  if (last.request.subjectId === undefined) last.request.subjectId = chat.subjectId ?? null;
  if (last.request.sentAt === undefined) last.request.sentAt = Date.now();
  return send(chat, last.request, chat.messages.length - 1);
}

async function send(chat, payload, replaceAt = chat.messages.length) {
  const { persist, request } = props;
  chat.busy = true;
  persist(chat);
  let message;
  try {
    const headers = { "Content-Type": "application/json" };
    if (props.profile) headers["X-Account-Id"] = props.profile.id;
    const result = await request("/api/ask", { method: "POST", headers, body: JSON.stringify(payload) });
    if (typeof result?.answer !== "string" || !result.answer.trim()) throw new Error(emptyAnswer);
    message = assistantMessage(result.answer, result.sources, result.choices, payload.question, payload.day, result.presentation, result);
  } catch (error) {
    message = { role: "service", text: error?.message || "Не удалось получить ответ.", request: payload };
  }
  const userMessage = chat.messages[replaceAt - 1];
  if (userMessage?.role === "user") delete userMessage.pending;
  chat.messages.splice(replaceAt, 1, message);
  chat.busy = false;
  persist(chat);
}
</script>

<template>
  <section id="view-assistant" class="chat-panel" :class="{ 'is-empty': !messages.length }" aria-label="Чат с ассистентом">
    <slot v-if="!messages.length" name="presentations" />
    <div id="chat-log" ref="scroll" class="chat-scroll">
      <div v-if="!messages.length" id="chat-welcome" class="chat-welcome">
        <h1>Чем помочь с занятием?</h1>
      </div>
      <h1 v-else class="sr-only">Чат с ассистентом</h1>
      <div :class="{ messages: messages.length > 0 }" role="log" aria-label="Сообщения">
        <article v-for="(message, index) in messages" :key="index" class="chat-message" :class="message.role"
          v-show="!(busy && message.role === 'service' && index === messages.length - 1)">
          <template v-if="message.role === 'service'">
            <p class="request-error">{{ message.text }}</p>
            <button v-if="index === messages.length - 1 && message.request?.question" type="button"
              class="choice-button retry-button" :disabled="busy" @click="retry">Повторить вопрос</button>
          </template>
          <template v-else>
            <span class="message-author sr-only">{{ message.role === "user" ? "Вы" : "Ассистент" }}</span>
            <AssistantReply v-if="message.role === 'assistant'" :text="message.text" />
            <div v-else class="message-body">{{ message.text }}</div>
          </template>
          <a v-if="message.presentation" :href="message.presentation" class="choice-button presentation-download" download>
            <Icon name="file" /> Скачать презентацию PPTX
          </a>
          <div v-if="message.sources?.length" class="message-sources">
            <h2 class="sources-heading">Источники</h2>
            <details v-for="source in message.sources" :key="source.source_id" class="source-detail">
              <summary><Icon name="file" /><span>{{ source.document }}<span v-if="source.section" class="source-section"> · {{ source.section }}</span></span></summary>
              <p>{{ source.text }}</p>
            </details>
          </div>
          <div v-if="message.choices?.length && index === messages.length - 1" class="message-choices">
            <button v-for="group in message.choices" :key="group" type="button" class="choice-button"
              @click="ask(group, group)">{{ group }}</button>
          </div>
          <button v-if="profile && message.calendarChanges?.length" class="choice-button" type="button"
            aria-haspopup="dialog" :disabled="busy" @click="showProposal(message)">Проверить изменения</button>
          <CopyReply v-if="message.role === 'assistant'" :text="message.text" />
        </article>
        <p v-if="busy" class="chat-pending">Готовлю ответ…</p>
      </div>
    </div>
    <div class="composer-dock">
      <Composer :disabled="busy" :model-label="modelLabel" :show-example="!messages.length"
        :models="models" :model-id="chat.modelId" :draft="chat.draft" @update:draft="chat.draft = $event"
        @select-model="emit('select-model', $event)" @send="ask" @import-schedule="showProposal()" />
    </div>
    <CalendarProposalDialog v-if="proposal && profile" :profile="profile" :changes="proposal.message?.calendarChanges"
      :model="chat.modelId" :apply="applyCalendar" :request="request" @close="closeProposal" @applied="applied" />
  </section>
</template>

<style scoped>
.request-error { color: var(--error); }
.retry-button { margin-block-start: .45rem; }
.presentation-download { display: inline-flex; align-items: center; gap: .45rem; margin-block: .65rem; text-decoration: none; }
.presentation-download svg { width: 1rem; height: 1rem; }
</style>
