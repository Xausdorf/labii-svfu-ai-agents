<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import ModelPicker from "./ModelPicker.vue";
import AssistantReply from "./AssistantReply.vue";
import Icon from "./Icon.vue";
import PresentationEditor from "./PresentationEditor.vue";
import { downloadPresentation } from "../presentation-drafts.js";
import { alternativeRetryModel } from "../presentation-chats.js";
import "../deck-themes.css";

const props = defineProps({
  models: Array, modelId: String,
  chat: { type: Object, required: true }, deck: Object, turn: Object,
  profile: { type: Object, required: true }, send: { type: Function, required: true }, save: { type: Function, required: true },
});
const emit = defineEmits(["login", "select-model"]);
const log = ref(null), opener = ref(null), editing = ref(null);
const saving = ref(false), downloading = ref(false), saveError = ref(""), downloadError = ref("");
const latestCard = computed(() => props.deck ? props.chat.messages.findLastIndex(m => m.presentationId === props.deck.id) : -1);
const question = computed(() => props.chat.draft.trim());
const canSend = computed(() => !props.chat.busy && question.value && [...question.value].length <= 2000);
const pendingQuestion = computed(() => props.turn?.body?.question);
const retryLabel = computed(() => {
  const alternative = alternativeRetryModel(props.turn, props.models, props.modelId);
  if (alternative) return `Отправить через ${alternative.label}`;
  const previous = props.models?.find(model => model.id === props.turn?.body?.model);
  if (previous && previous.id !== props.modelId) return `Повторить через ${previous.label}`;
  return "Повторить запрос";
});
let downloadRequest;
function scrollToEnd() { if (log.value) log.value.scrollTop = log.value.scrollHeight; }
onMounted(scrollToEnd);
watch(() => [props.chat.messages.length, props.turn, props.chat.busy], async () => {
  const pane = log.value;
  if (!pane || pane.scrollHeight - pane.clientHeight - pane.scrollTop > 80) return;
  await nextTick(); scrollToEnd();
});
function submit() {
  if (!canSend.value) return;
  const text = question.value;
  props.chat.draft = "";
  props.send(props.chat, text);
  nextTick(scrollToEnd);
}
function enter(event) {
  if (event.shiftKey || event.isComposing) return;
  event.preventDefault(); submit();
}
function edit() { saveError.value = ""; editing.value = props.deck; }
async function closeEditor() {
  editing.value = null;
  await nextTick();
  opener.value?.focus({ preventScroll: true });
}
async function saveDeck(deck) {
  if (saving.value) return;
  saving.value = true; saveError.value = "";
  try {
    await props.save("save", { chatId: props.chat.id, slides: deck.slides, expectedRevision: deck.revision });
    await closeEditor();
  } catch (error) { saveError.value = error.message; }
  finally { saving.value = false; }
}
async function download() {
  if (downloading.value) return;
  downloadError.value = ""; downloading.value = true;
  downloadRequest = new AbortController();
  try { await downloadPresentation(props.deck, downloadRequest.signal); }
  catch (error) { if (!downloadRequest.signal.aborted) downloadError.value = error.message; }
  finally { downloading.value = false; }
}
onBeforeUnmount(() => downloadRequest?.abort());
</script>

<template>
  <section class="chat-panel presentation-chat" aria-label="Чат презентации">
    <h1 class="sr-only" tabindex="-1">Чат презентации. {{ chat.title || chat.brief }}</h1>
    <div ref="log" class="chat-scroll">
      <div class="messages" role="log" aria-label="Сообщения о презентации">
        <template v-for="(message, index) in chat.messages" :key="index">
          <div v-if="index === latestCard" class="presentation-result">
            <button type="button" class="open-slides" :disabled="chat.busy" :aria-label="'Открыть презентацию «' + deck.title + '»'"
              data-open-generated-deck @click="opener = $event.currentTarget; edit()">
              <span class="result-cover" :data-deck-theme="deck.theme" aria-hidden="true">
                <span class="deck-cover-art"></span><strong>{{ deck.title }}</strong>
              </span>
              <span class="result-label">Открыть слайды <i aria-hidden="true"></i></span>
            </button>
            <button type="button" class="deck-action result-download" aria-label="Скачать презентацию в PPTX"
              :disabled="downloading" @click="download">{{ downloading ? "Скачиваем…" : "Скачать PPTX" }}</button>
          </div>
          <article class="chat-message" :class="message.role">
            <AssistantReply v-if="message.role === 'assistant'" :text="message.text" />
            <p v-else class="message-body">{{ message.text }}</p>
          </article>
        </template>
        <article v-if="pendingQuestion || !chat.messages.length" class="chat-message user"><p class="message-body">{{ pendingQuestion || chat.brief }}</p></article>
        <div v-if="chat.busy" class="slide-progress" role="status">
          <svg class="slide-waves" aria-hidden="true" viewBox="0 0 640 256" preserveAspectRatio="xMidYMid slice">
            <defs>
              <linearGradient id="wave-light" x1="0%" y1="50%" x2="100%" y2="35%">
                <stop offset="0" stop-color="#748be6"/><stop offset=".42" stop-color="#a7e6f4"/>
                <stop offset=".72" stop-color="#b2b7ff"/><stop offset="1" stop-color="#686ce6"/>
              </linearGradient>
              <path id="slide-wave-path" d="M-70 159 C57 236 114 218 205 138 S332 52 405 112 S515 198 701 33"/>
            </defs>
            <g fill="none" stroke="url(#wave-light)">
              <use href="#slide-wave-path" class="wave-glow" stroke-width="46"/>
              <use href="#slide-wave-path" class="wave-ribbon" stroke-width="9"/>
              <use href="#slide-wave-path" class="wave-edge" stroke-width="2.5"/>
              <path class="wave-echo" stroke-width="6" d="M-60 102 C20 83 63 107 141 148 S254 231 345 176 S460 51 547 85 S616 98 695 51"/>
            </g>
          </svg>
          <span>{{ deck ? "Обновляю слайды…" : "Готовлю презентацию…" }}</span>
        </div>
        <p v-else-if="turn?.error" class="turn-error" role="alert">{{ turn.error }}
          <button v-if="pendingQuestion && !profile.guest" type="button" class="deck-action" @click="send(chat, pendingQuestion, true)">{{ retryLabel }}</button>
        </p>
        <button v-else-if="!chat.messages.length && !profile.guest" type="button" class="deck-action resume-turn" @click="send(chat, chat.brief)">Подготовить слайды</button>
        <p v-if="downloadError" class="turn-error" role="alert">{{ downloadError }}</p>
      </div>
    </div>
    <div v-if="profile.guest" class="composer-dock">
      <button type="button" class="chat-sign-in" @click="emit('login')">Войти, чтобы продолжить</button>
    </div>
    <div v-else class="composer-dock">
      <form class="composer slide-composer" data-opal-trail="composer" @submit.prevent="submit">
        <label class="sr-only" for="chat-question">Сообщение о презентации</label>
        <textarea id="chat-question" v-model="chat.draft" rows="1" maxlength="2000"
          :placeholder="deck ? 'Какие правки внести в слайды?' : 'Сообщение о презентации…'" @keydown.enter="enter"></textarea>
        <ModelPicker :models="models" :model-id="modelId" :disabled="chat.busy" @select="emit('select-model', $event)" />
        <button type="submit" class="send-button" aria-label="Отправить сообщение" :disabled="!canSend"><Icon name="send" /></button>
      </form>
    </div>
    <PresentationEditor v-if="editing" :deck="editing" :saving="saving" :error="saveError" @saved="saveDeck" @close="closeEditor" />
  </section>
</template>

<style scoped>
.presentation-result, .slide-progress { width: min(100%, 28rem); overflow: hidden; border-radius: 1rem; }
.presentation-result { position: relative; display: grid; background: var(--control-surface); border: 1px solid var(--glass-divider); }
.open-slides { display: grid; width: 100%; padding: 0; text-align: start; border: 0; background: transparent; }
.open-slides:focus-visible { outline-offset: -3px; }
.result-cover { position: relative; isolation: isolate; display: flex; align-items: flex-start; aspect-ratio: 2.5;
  overflow: hidden; background: var(--deck-paper, var(--user-fill)); color: var(--deck-ink, var(--ink)); }
.result-cover strong { position: relative; max-width: 90%; padding: 5%; font-size: clamp(1.35rem, 2.8vw, 2.1rem);
  font-weight: 600; letter-spacing: -.025em; line-height: 1.13; overflow-wrap: anywhere; }
.result-label { display: flex; align-items: center; gap: .5rem; min-height: 3.65rem; padding: .45rem 8.5rem .45rem 1rem; color: var(--accent); font-weight: 530; }
.result-label i { width: .44rem; height: .44rem; border: solid currentColor; border-width: 1.5px 1.5px 0 0; transform: rotate(45deg); }
.open-slides:hover:enabled .result-label { text-decoration: underline; text-underline-offset: .2em; }
.result-download { position: absolute; inset: auto .5rem .45rem auto; min-height: 2.75rem; }
.slide-progress { position: relative; isolation: isolate; display: grid; align-items: end; aspect-ratio: 2.5;
  background: linear-gradient(115deg,#182544,#21274b 56%,#2a2a57); color: #fbfcff; }
.slide-progress > span { z-index: 1; padding: .8rem 1.15rem; background: linear-gradient(transparent, #14192ee8);
  font-size: .94rem; font-weight: 540; }
.slide-waves { position: absolute; inset: 0; width: 100%; height: 100%; }
.wave-glow { filter: blur(24px); opacity: .8; }
.wave-ribbon { filter: blur(7px); }
.wave-edge { filter: blur(2px); opacity: .74; }
.wave-echo { filter: blur(6px); opacity: .43; }
@media (prefers-reduced-motion: no-preference) {
  .slide-waves g { transform-origin: center; animation: drift 4.8s ease-in-out infinite alternate; }
  .wave-echo { animation: drift 3.5s ease-in-out infinite alternate-reverse; }
  @keyframes drift { from { transform: translate(-2%, 5%) scaleY(.92); } to { transform: translate(3%, -4%) scaleY(1.12); } }
}
@media (max-width: 25rem) {
  .result-label { padding-inline: .7rem 7rem; }
  .result-download { font-size: .85rem; padding-inline: .6rem; }
}
@media (prefers-contrast: more), (forced-colors: active) {
  .slide-waves { display: none; }
}
.turn-error { color: var(--error); }
.turn-error button { display: block; margin-top: .5rem; }
.resume-turn { justify-self: start; align-self: flex-start; }
.slide-composer { grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: "input send"; }
.slide-composer:has(.model-picker) { grid-template-columns: minmax(0, 1fr) auto auto; grid-template-areas: "input model send"; }
.slide-composer .model-picker { margin: .25rem; }
@media (max-width: 36rem) {
  .slide-composer:has(.model-picker) { grid-template-columns: 1fr auto; grid-template-areas: "input input" "model send"; }
}
.chat-panel.presentation-chat .slide-composer::before, .chat-panel.presentation-chat .slide-composer::after { grid-row: 1 / -1; }
.slide-composer textarea { padding-inline-start: var(--entry-inset); }
:global([data-low-vision] .presentation-chat .slide-waves) { display: none; }
:global([data-low-vision] .presentation-chat .result-download) { position: static; justify-self: start; margin: 0 .7rem .7rem; }
:global([data-low-vision] .presentation-chat .result-label) { padding-inline: .7rem; }
</style>
