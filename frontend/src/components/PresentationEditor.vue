<script setup>
import { computed, nextTick, onMounted, ref, useId } from "vue";
import Icon from "./Icon.vue";
import "../deck-themes.css";

const props = defineProps({ deck: { type: Object, required: true }, error: { type: String, default: "" }, saving: Boolean });
const emit = defineEmits(["saved", "close"]);
const dialog = ref(null);
const titleField = ref(null);
const slideNav = ref(null);
const headingId = useId();
const slides = ref(props.deck.slides.length
  ? props.deck.slides.map(slide => ({ ...slide }))
  : [{ id: crypto.randomUUID(), title: props.deck.title || "Новая презентация", body: "" }]);
const active = ref(0);
const current = computed(() => slides.value[active.value]);
const documentTitle = computed(() => slides.value[0].title.trim() || "Новая презентация");

onMounted(() => {
  dialog.value.showModal();
  if (window.matchMedia("(pointer: fine)").matches) {
    titleField.value.focus();
    titleField.value.select();
  }
});

async function addSlide() {
  slides.value.push({ id: crypto.randomUUID(), title: "", body: "" });
  active.value = slides.value.length - 1;
  await nextTick();
  if (slideNav.value) slideNav.value.scrollLeft = slideNav.value.scrollWidth;
  titleField.value.focus();
}

function save() {
  const updated = slides.value.map(slide => ({ ...slide }));
  updated[0].title = documentTitle.value;
  emit("saved", { ...props.deck, title: documentTitle.value, slides: updated });
}

function cancel() {
  if (props.saving) return;
  dialog.value.close();
  emit("close");
}
</script>

<template>
  <dialog ref="dialog" class="presentation-editor glass-surface" :aria-labelledby="headingId" @cancel.prevent="cancel">
    <div class="editor-layout">
      <header class="editor-header">
        <h2 :id="headingId" tabindex="-1" autofocus>{{ documentTitle }}</h2>
        <button type="button" class="cancel" :disabled="saving" @click="cancel">Отмена</button>
        <button type="button" class="done" :disabled="saving" @click="save">Готово</button>
      </header>
      <div class="editor-workspace">
        <div class="slide-counter" aria-live="polite">Слайд {{ active + 1 }} из {{ slides.length }}</div>
        <div class="slide-page" :class="{ 'title-page': active === 0 }" :data-deck-theme="deck.theme">
          <span v-if="active === 0" class="deck-cover-art" aria-hidden="true"></span>
          <div class="slide-content">
            <textarea ref="titleField" v-model="current.title" class="title-field" rows="2" aria-label="Заголовок слайда"
              placeholder="Заголовок слайда" spellcheck="true" />
            <textarea v-model="current.body" class="body-field" rows="3" aria-label="Текст слайда"
              placeholder="Текст слайда" spellcheck="true" />
          </div>
        </div>
      </div>
      <p v-if="error" role="alert" class="save-error">{{ error }}</p>
      <footer class="editor-footer">
        <nav ref="slideNav" aria-label="Выбор слайда">
          <button v-for="(slide, i) in slides" :key="slide.id" type="button" class="slide-link"
            :aria-current="active === i ? 'step' : undefined" :aria-label="'Слайд ' + (i + 1) + (slide.title ? '. ' + slide.title : '')"
            :title="slide.title || 'Слайд ' + (i + 1)" @click="active = i">{{ i + 1 }}</button>
        </nav>
        <button type="button" class="add-slide" aria-label="Добавить слайд" @click="addSlide">
          <Icon name="plus" /><span><span class="add-verb">Добавить </span>слайд</span>
        </button>
      </footer>
    </div>
  </dialog>
</template>

<style scoped>
.presentation-editor {
  width: min(48rem, calc(100% - 2rem)); max-width: none; max-height: calc(100dvh - 2rem);
  padding: 0; overflow: auto; color: var(--ink); border-radius: var(--panel-radius);
}
.presentation-editor::backdrop { background: var(--scrim); }
.editor-layout { display: flex; flex-direction: column; }
.editor-header, .editor-footer { display: flex; align-items: center; gap: .5rem; padding: .65rem clamp(.75rem, 2vw, 1.25rem); }
.editor-header { border-bottom: 1px solid var(--glass-divider); }
.editor-header h2 {
  flex: 1; min-width: 0; margin: 0 .4rem 0 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap;
  font-size: 1.1rem; font-weight: 620; line-height: 1.3;
}
.editor-header h2:focus { outline: none; }
button {
  min-height: 2.75rem; padding: .45rem .8rem; border: 1px solid transparent;
  border-radius: var(--control-radius); font: inherit; font-weight: 570; line-height: 1.1;
  color: var(--ink); background: transparent;
}
button:hover { background: var(--control-hover); }
button.done { background: var(--accent); color: var(--on-accent); }
button.done:hover { background: var(--button-hover); }
.editor-workspace { padding: .9rem clamp(.75rem, 4vw, 2rem) clamp(1rem, 3vw, 1.5rem); }
.slide-counter { margin-bottom: .5rem; color: var(--secondary); font-size: .875rem; font-variant-numeric: tabular-nums; }
.slide-page {
  position: relative; container-type: inline-size; aspect-ratio: 16 / 9; overflow: hidden;
  background: var(--surface); color: var(--ink); border: 1px solid var(--glass-divider);
}
.slide-page.title-page { background: var(--deck-paper, var(--surface)); color: var(--deck-ink, var(--ink)); }
.slide-page .deck-cover-art { inset: auto 0 0 auto; width: 47%; aspect-ratio: 16 / 9; }
.slide-content {
  position: absolute; inset: 0; display: grid; align-content: center;
  grid-template-rows: auto auto; gap: 2cqw; padding: 5cqw 7cqw;
}
.title-page .slide-content { padding-inline-end: 16cqw; }
.slide-content textarea {
  display: block; width: 100%; min-width: 0; min-height: 0; resize: none; padding: .12em .2em;
  border: 1px solid transparent; border-radius: .15em; font-family: inherit;
  line-height: 1.2; color: inherit; caret-color: currentColor; background: transparent;
  scrollbar-width: thin; overflow-wrap: anywhere;
}
.slide-content textarea:focus { outline: 2px solid currentColor; outline-offset: 1px; }
.slide-content textarea::placeholder { color: inherit; opacity: .77; }
.title-field { height: 2.75em; font-size: clamp(1.35rem, 7cqw, 3.15rem); font-weight: 620; letter-spacing: -.025em; }
.body-field { height: 3.95em; font-size: clamp(.95rem, 3.2cqw, 1.4rem); font-weight: 450; }
@supports (field-sizing: content) {
  .slide-content textarea { field-sizing: content; height: auto; min-height: 1.6em; }
  .slide-content .title-field { max-height: 2.75em; }
  .slide-content .body-field { max-height: 3.95em; }
}
.editor-footer { justify-content: space-between; border-top: 1px solid var(--glass-divider); }
.save-error { margin: 0; padding: 0 1.25rem .75rem; color: var(--error); overflow-wrap: anywhere; }
.editor-footer nav { display: flex; align-items: center; gap: .2rem; min-width: 0; overflow-x: auto; padding: .2rem; }
.slide-link { min-width: 2.4rem; padding-inline: .5rem; font-variant-numeric: tabular-nums; }
.slide-link[aria-current] { color: var(--on-accent); background: var(--accent); }
.add-slide { display: inline-flex; align-items: center; gap: .4rem; flex-shrink: 0; }
.add-slide .icon { width: .95rem; height: .95rem; }
@media (max-width: 33rem) {
  .presentation-editor { width: calc(100% - 1rem); max-height: calc(100dvh - 1rem); }
  .editor-header, .editor-footer { gap: .15rem; padding-inline: .55rem; }
  .editor-header h2 { font-size: 1rem; }
  .editor-workspace { padding-inline: .55rem; }
  .slide-content { padding: 3cqw 4cqw; grid-template-rows: repeat(2, minmax(0, 1fr)); }
  .slide-content textarea { height: 100%; }
}
@media (max-width: 25rem) {
  .add-verb { display: none; }
  .add-slide > span::first-letter { text-transform: uppercase; }
}
:global(:root[data-low-vision] .slide-page) { color: var(--ink); background: var(--surface); border-color: var(--stroke); }
:global(:root[data-low-vision] .slide-page .deck-cover-art) { display: none; }
@media (forced-colors: active) {
  .slide-link[aria-current], button.done, .slide-page { border-color: ButtonText; }
  .deck-cover-art { display: none; }
}
</style>
