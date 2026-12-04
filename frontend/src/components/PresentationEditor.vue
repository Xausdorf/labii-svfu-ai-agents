<script setup>
import { dialogBackdrop } from "../dialog-backdrop.js";
import { computed, nextTick, onBeforeUnmount, onMounted, ref, useId, watch } from "vue";
import { downloadPresentation, editedPresentation } from "../presentation-drafts.js";
import Icon from "./Icon.vue";
import "../deck-themes.css";

const props = defineProps({
  deck: { type: Object, required: true }, error: { type: String, default: "" }, saving: Boolean, isNew: Boolean,
});
const emit = defineEmits(["saved", "close"]);
const dialog = ref(null), confirmation = ref(null), titleField = ref(null), slideNav = ref(null), workspace = ref(null);
const headingId = useId(), confirmId = useId();
const slides = ref(props.deck.slides.map(slide => ({ ...slide })));
const active = ref(0), downloadBusy = ref(false), localError = ref("");
const current = computed(() => slides.value[active.value]);
const documentTitle = computed(() => slides.value[0]?.title.trim() || "Презентация");
const dirty = computed(() => JSON.stringify(slides.value) !== JSON.stringify(props.deck.slides));
let downloadRequest;
onMounted(() => dialog.value.showModal());
onBeforeUnmount(() => downloadRequest?.abort());
watch(active, () => { if (workspace.value) workspace.value.scrollTop = 0; });
watch(slides, () => { localError.value = ""; }, { deep: true });

async function addSlide() {
  if (!current.value.title.trim() && !current.value.body.trim()) {
    titleField.value.focus();
    return;
  }
  if (slides.value.length >= 256) {
    localError.value = "В презентации может быть до 256 слайдов.";
    return;
  }
  slides.value.push({ id: crypto.randomUUID(), title: "", body: "" });
  active.value = slides.value.length - 1;
  await nextTick();
  if (slideNav.value) slideNav.value.scrollLeft = slideNav.value.scrollWidth;
  titleField.value.focus();
}

function snapshot() {
  try { return editedPresentation(props.deck, slides.value); }
  catch (error) {
    localError.value = error.message;
    titleField.value?.focus();
    return null;
  }
}
function save() {
  confirmation.value?.close();
  const deck = snapshot();
  if (deck) emit("saved", deck);
}
async function download() {
  if (downloadBusy.value) return;
  const deck = snapshot();
  if (!deck) return;
  localError.value = "";
  downloadBusy.value = true;
  downloadRequest = new AbortController();
  try { await downloadPresentation(deck, downloadRequest.signal); }
  catch (error) {
    if (!downloadRequest.signal.aborted) {
      localError.value = error instanceof TypeError ? "Не удалось скачать файл. Проверьте соединение с сервером." : error.message;
    }
  }
  finally { downloadBusy.value = false; }
}
function close() {
  confirmation.value?.close();
  dialog.value.close();
  emit("close");
}
function requestClose() {
  if (props.saving) return;
  if (dirty.value || props.isNew) confirmation.value.showModal();
  else close();
}
</script>

<template>
  <dialog ref="dialog" class="presentation-editor glass-surface" :aria-labelledby="headingId" v-on="dialogBackdrop" @cancel.prevent="requestClose">
    <div class="editor-layout">
      <header class="editor-header">
        <h2 :id="headingId" class="deck-dialog-title" tabindex="-1" autofocus>{{ documentTitle }}</h2>
        <button type="button" class="cancel deck-action deck-action--icon" :disabled="saving" aria-label="Закрыть редактор" @click="requestClose"><Icon name="close" /></button>
      </header>
      <div ref="workspace" class="editor-workspace">
        <div class="slide-counter" aria-live="polite">Слайд {{ active + 1 }} из {{ slides.length }}</div>
        <div class="slide-page" :class="{ 'title-page': active === 0 }" :data-deck-theme="deck.theme">
          <div class="slide-content" :key="current.id">
            <div class="field-wrap title-wrap" :data-text="current.title || 'Заголовок слайда'">
              <textarea ref="titleField" v-model="current.title" class="title-field" aria-label="Заголовок слайда"
                placeholder="Заголовок слайда" rows="1" spellcheck="true" />
            </div>
            <div class="field-wrap body-wrap" :data-text="current.body || 'Текст слайда'">
              <textarea v-model="current.body" class="body-field" aria-label="Текст слайда"
                placeholder="Текст слайда" rows="1" spellcheck="true" />
            </div>
          </div>
        </div>
        <div class="slide-tools">
          <nav ref="slideNav" aria-label="Выбор слайда">
            <button v-for="(slide, i) in slides" :key="slide.id" type="button" class="slide-link"
              :aria-current="active === i ? 'step' : undefined" :aria-label="'Слайд ' + (i + 1) + (slide.title ? '. ' + slide.title : '')"
              :title="slide.title || 'Слайд ' + (i + 1)" @click="active = i">{{ i + 1 }}</button>
          </nav>
          <button type="button" class="add-slide deck-action" aria-label="Добавить слайд" @click="addSlide"><Icon name="plus" />Слайд</button>
        </div>
      </div>
      <footer class="editor-footer">
        <p v-if="localError || error" role="alert" class="save-error">{{ localError || error }}</p>
        <button type="button" class="download deck-action" :disabled="downloadBusy" @click="download">{{ downloadBusy ? "Скачиваем…" : "Скачать PPTX" }}</button>
        <button type="button" class="done deck-action deck-action--primary" :disabled="saving" @click="save">{{ saving ? "Сохраняем…" : "Сохранить" }}</button>
      </footer>
    </div>
  </dialog>
  <dialog ref="confirmation" class="editor-confirm glass-surface" :aria-labelledby="confirmId" v-on="dialogBackdrop">
    <h2 :id="confirmId" class="deck-dialog-title">{{ isNew ? "Сохранить презентацию?" : "Сохранить изменения?" }}</h2>
    <p>{{ deck.chatId ? "Изменения будут сохранены в чате презентации." : "Черновик будет доступен в этом браузере." }}</p>
    <div>
      <button type="button" class="deck-action deck-action--quiet" autofocus @click="confirmation.close()">Вернуться к слайдам</button>
      <button type="button" class="deck-action" @click="close">Не сохранять</button>
      <button type="button" class="deck-action deck-action--primary" @click="save">Сохранить</button>
    </div>
  </dialog>
</template>

<style scoped>
.presentation-editor { width: min(48rem, calc(100% - 1.5rem)); max-width: none; max-height: calc(100dvh - 1.5rem);
  padding: 0; overflow: hidden; color: var(--ink); border-radius: var(--panel-radius); }
.presentation-editor::backdrop, .editor-confirm::backdrop { background: var(--scrim); }
.editor-layout { display: flex; flex-direction: column; max-height: calc(100dvh - 1.5rem - 2px); }
.editor-header, .editor-footer { flex: none; display: flex; align-items: center; gap: .55rem; padding: .7rem clamp(1rem, 3vw, 1.5rem); }
.editor-header { justify-content: space-between; border-bottom: 1px solid var(--glass-divider); }
.editor-header h2 { min-width: 0; max-height: 4lh; overflow: auto; scrollbar-width: thin;
  text-wrap: pretty; font-size: clamp(1.2rem, 3vw, 1.55rem); }
.editor-header h2:focus { outline: none; }
.icon { width: 1rem; height: 1rem; }
.editor-workspace { min-height: 0; overflow: auto; overscroll-behavior: contain; scrollbar-width: thin; padding: .8rem clamp(.65rem, 3vw, 1.5rem) .45rem; }
.slide-counter { margin-bottom: .55rem; color: var(--secondary); font-size: .85rem; font-weight: 500; font-variant-numeric: tabular-nums; }
.slide-page { container-type: inline-size; display: grid; align-items: start; aspect-ratio: 16 / 9;
  background: #fff; color: #1b2540; border: 1px solid var(--glass-divider); border-radius: .7rem; }
.slide-page.title-page { grid-template-rows: auto 1fr; background: var(--deck-paper, var(--surface)); color: var(--deck-ink, var(--ink)); }
.title-page::before { content: ""; height: max(1px, .38cqw); margin: 7cqw 6.15cqw 0; background: var(--deck-mark); }
.slide-content { display: grid; align-content: start; min-width: 0; gap: clamp(.65rem, 2cqw, 1.1rem); padding: 4.5cqw 6.15cqw; }
.title-page .slide-content { align-self: end; padding-block-end: 7.5cqw; }
.field-wrap { position: relative; min-width: 0; font-family: inherit; }
.field-wrap::after, .field-wrap textarea { display: block; box-sizing: border-box; width: 100%; min-width: 0; padding: .15em .18em;
  white-space: pre-wrap; overflow-wrap: anywhere; tab-size: 4; font: inherit; letter-spacing: inherit; }
.field-wrap::after { content: attr(data-text) " "; visibility: hidden; pointer-events: none; }
.field-wrap textarea { position: absolute; inset: 0; height: 100%; overflow: hidden; resize: none; margin: 0;
  color: inherit; caret-color: currentColor; background: transparent; border: 0; border-radius: .12rem; }
.field-wrap textarea:focus { outline: 2px solid currentColor; outline-offset: 1px; }
.field-wrap textarea::placeholder { color: inherit; opacity: .78; }
.title-wrap { font-size: clamp(1.3rem, 5.5cqw, 2.65rem); font-weight: 620; letter-spacing: -.02em; line-height: 1.13; }
.body-wrap { font-size: clamp(1rem, 3cqw, 1.35rem); font-weight: 450; line-height: 1.38; }
.title-page .title-wrap { font-size: clamp(1.35rem, 7cqw, 3.8rem); line-height: 1.05; }
.title-page .body-wrap { color: var(--deck-subtitle, inherit); }
.slide-tools, .slide-tools nav { display: flex; align-items: center; }
.slide-tools { justify-content: space-between; gap: .45rem; margin-block: .55rem .15rem; }
.slide-tools nav { gap: .15rem; min-width: 0; overflow-x: auto; padding: .25rem; scrollbar-width: thin; }
.slide-link { flex: none; min-width: 2.75rem; min-height: 2.75rem; padding-inline: .4rem;
  border: 1px solid transparent; border-radius: 100vmax; background: transparent; color: var(--secondary);
  font: inherit; font-weight: 530; font-variant-numeric: tabular-nums; }
.slide-link:hover { background: var(--control-hover); }
.slide-link[aria-current] { color: var(--accent); background: var(--control-surface); border-color: var(--control-border); box-shadow: var(--control-light); }
.add-slide { flex: none; min-height: 2.75rem; padding-inline: .85rem; }
.editor-footer { flex-wrap: wrap; justify-content: flex-end; border-top: 1px solid var(--glass-divider); }
.save-error { flex-basis: 100%; color: var(--error); margin: 0; overflow-wrap: anywhere; }
.editor-confirm { max-width: none; width: min(30rem, calc(100% - 1.5rem)); color: var(--ink); border-radius: var(--panel-radius); padding: clamp(1.15rem, 3.5vw, 1.75rem); }
.editor-confirm p { color: var(--secondary); }
.editor-confirm div { display: flex; justify-content: flex-end; gap: .35rem; flex-wrap: wrap; }
@media (max-width: 33rem) {
  .editor-header, .editor-footer { padding: .4rem .65rem; }
  .slide-content { padding: 4cqw; }
  .slide-link { min-width: 2.25rem; }
}
@media (max-width: 23rem) {
  .editor-footer { column-gap: .3rem; padding-inline: .4rem; }
  .editor-footer button { padding-inline: .4rem; }
}
:global(:root[data-low-vision] .slide-page) { color: var(--ink); background: var(--surface); border-color: var(--stroke); }
:global(:root[data-low-vision] .title-page .body-wrap) { color: inherit; }
:global(:root[data-low-vision] .title-page)::before { background: currentColor; }
@media (forced-colors: active) {
  .slide-link[aria-current], .slide-page { border-color: ButtonText; }
  .title-page::before { background: CanvasText; }
}
</style>
