<script setup>
import { nextTick, onMounted, onUnmounted, ref } from "vue";
import Icon from "./Icon.vue";
import { deletePresentation, generatedPresentation, presentationPrefix, PresentationConflict, readPresentations, writePresentation } from "../presentation-drafts.js";
import HistoryActionDialog from "./HistoryActionDialog.vue";
import PresentationBrief from "./PresentationBrief.vue";
import PresentationEditor from "./PresentationEditor.vue";
import PresentationShelf from "./PresentationShelf.vue";

const props = defineProps({
  owner: { type: String, required: true },
  models: { type: Array, required: true },
  modelId: { type: String, required: true },
  generate: { type: Function, required: true },
  compact: Boolean,
});
const decks = ref([]), editing = ref(null), error = ref("");
const composing = ref(false);
const shelf = ref(null), removal = ref(null), saving = ref(false), announcement = ref("");
const library = ref(null), entry = ref(null), browsing = ref(false);
let libraryOpener;
let opener, original, focusIndex;

function load() {
  try { decks.value = readPresentations(localStorage, props.owner); }
  catch { error.value = "Черновики недоступны. Разрешите браузеру сохранять данные этого сайта."; }
}
function onStorage(event) {
  if (event.key === null || event.key.startsWith(presentationPrefix(props.owner))) load();
}
onMounted(() => { load(); window.addEventListener("storage", onStorage); });
onUnmounted(() => window.removeEventListener("storage", onStorage));

async function browse() {
  libraryOpener = document.activeElement;
  browsing.value = true;
  await nextTick();
  library.value.showModal();
}
async function closeLibrary() {
  library.value.close();
  browsing.value = false;
  await nextTick();
  if (libraryOpener?.getClientRects().length) libraryOpener.focus();
  else (entry.value?.getClientRects().length ? entry.value : shelf.value?.browseButton)?.focus();
}

function open(deck = null) {
  opener = document.activeElement;
  focusIndex = decks.value.indexOf(deck);
  original = deck;
  error.value = "";
  announcement.value = "";
  editing.value = deck;
  composing.value = !deck;
}
function askRemove(deck, button) {
  opener = button;
  focusIndex = decks.value.indexOf(deck);
  error.value = "";
  announcement.value = "";
  removal.value = { kind: "delete-presentation", title: deck.title, deck };
}
async function remove(action) {
  try {
    await deletePresentation(localStorage, props.owner, action.deck);
  } catch (cause) {
    if (cause instanceof PresentationConflict) { load(); throw cause; }
    throw new Error("Не удалось удалить презентацию. Проверьте доступ браузера к хранилищу и попробуйте ещё раз.");
  }
  decks.value = decks.value.filter(deck => deck.id !== action.deck.id);
  announcement.value = "Презентация «" + action.title + "» удалена.";
}
async function close() {
  editing.value = null;
  removal.value = null;
  composing.value = false;
  error.value = "";
  await nextTick();
  if (opener?.isConnected) opener.focus({ preventScroll: true });
  else if (browsing.value) {
    const cards = library.value.querySelectorAll("[data-library-card]");
    (cards[Math.min(focusIndex, cards.length - 1)] || library.value.querySelector("[data-library-create]"))?.focus();
  } else shelf.value?.focusCard(focusIndex);
}
async function persist(deck) {
  if (saving.value) return false;
  saving.value = true;
  try {
    const saved = await writePresentation(localStorage, props.owner, deck, original);
    decks.value = [saved, ...decks.value.filter(item => item.id !== deck.id)];
    original = saved;
    return true;
  } catch (cause) {
    error.value = cause instanceof PresentationConflict ? cause.message :
      "Не удалось сохранить черновик. Проверьте свободное место и разрешение браузера на хранение данных.";
    return false;
  } finally { saving.value = false; }
}
function showGenerated(result) {
  const deck = generatedPresentation(result, decks.value.length);
  composing.value = false;
  editing.value = deck;
}
async function save(deck) {
  if (await persist(deck)) {
    await close();
    announcement.value = "Сохранено в этом браузере.";
  }
}
</script>

<template>
  <div class="presentation-library" :class="{ 'is-compact': compact }">
    <button ref="entry" type="button" class="library-entry" aria-haspopup="dialog" @click="browse">
      <span>Презентации</span><i aria-hidden="true" />
    </button>
    <PresentationShelf ref="shelf" :items="decks" @browse="browse" @create="open()" @remove="askRemove"
      @open="id => open(decks.find(deck => deck.id === id))" />
    <dialog v-if="browsing" ref="library" class="library-dialog glass-surface" aria-labelledby="deck-library-heading"
      @cancel.prevent="closeLibrary" @click.self="closeLibrary">
      <div class="library-panel">
        <header><h2 id="deck-library-heading" tabindex="-1" autofocus>Презентации</h2>
          <button type="button" class="library-icon" aria-label="Закрыть библиотеку" @click="closeLibrary"><Icon name="close" /></button>
        </header>
        <button type="button" class="library-create" data-library-create @click="open()"><Icon name="plus" />Создать презентацию</button>
        <p v-if="!decks.length">Здесь появятся сохранённые презентации.</p>
        <ul v-else>
          <li v-for="deck in decks" :key="deck.id">
            <button type="button" data-library-card @click="open(deck)">{{ deck.title }}</button>
            <button type="button" class="library-icon" :aria-label="'Удалить презентацию «' + deck.title + '»'" @click="askRemove(deck, $event.currentTarget)"><Icon name="trash" /></button>
          </li>
        </ul>
        <p v-if="announcement" class="library-status" role="status">{{ announcement }}</p>
      </div>
    </dialog>
    <p v-if="error && !editing" role="alert">{{ error }}</p>
    <PresentationBrief v-if="composing" :models="models" :model-id="modelId" :generate="generate"
      @ready="showGenerated" @close="close" />
    <PresentationEditor v-if="editing" :key="editing.id" :deck="editing" :is-new="!original" :error="error" :saving="saving" @saved="save" @close="close" />
    <HistoryActionDialog v-if="removal" :action="removal" :submit="remove" @cancel="close" @done="close" />
    <p v-if="announcement && !browsing" class="library-status" role="status">{{ announcement }}</p>
  </div>
</template>

<style scoped>
.presentation-library {
  flex: none; width: min(var(--column), calc(100% - 2 * var(--gutter))); min-width: 0;
  margin: 0 auto clamp(1.65rem, 4.5vh, 2.75rem);
}
.presentation-library > p { color: var(--error); }
.presentation-library .library-status { margin: .4rem 0 0; font-size: .9rem; color: var(--secondary); }
.library-entry { display: none; align-items: center; gap: .65rem; min-height: 2.75rem; padding: .35rem .8rem;
  color: var(--ink); border: 1px solid var(--glass-edge); background: var(--control-surface); border-radius: var(--control-radius); font: inherit; }
.library-entry i { width: .45rem; height: .45rem; border: solid currentColor; border-width: 0 1.5px 1.5px 0; transform: rotate(-45deg); }
.is-compact { margin: 0 auto .4rem; }
.is-compact .library-entry { display: inline-flex; }
.is-compact :deep(.presentation-shelf) { display: none; }
@media (max-height: 39rem) {
  .presentation-library { margin: 0 auto .35rem; }
  .library-entry { display: inline-flex; }
  .presentation-library :deep(.presentation-shelf) { display: none; }
}
.library-dialog { color: var(--ink); padding: 0; width: min(32rem, calc(100% - 1.5rem)); max-height: calc(100dvh - 1.5rem); border-radius: var(--panel-radius); }
.library-dialog::backdrop { background: var(--scrim); }
.library-panel { padding: clamp(.85rem,3vw,1.4rem); }
.library-panel header, .library-panel li { display: flex; align-items: center; gap: .5rem; justify-content: space-between; }
.library-panel h2 { margin: 0; font-size: 1.35rem; }
.library-panel button { min-height: 2.75rem; color: var(--ink); border: 0; background: transparent; border-radius: var(--control-radius); font: inherit; }
.library-panel button:hover, .library-entry:hover { background: var(--control-hover); }
.library-panel .library-create { display: inline-flex; align-items: center; gap: .4rem; margin: .4rem 0; padding: .3rem .65rem; background: var(--control-surface); border: 1px solid var(--control-border); }
.library-panel ul { list-style: none; margin: .4rem 0 0; padding: 0; }
.library-panel li { padding-block: .2rem; border-top: 1px solid var(--glass-divider); }
.library-panel [data-library-card] { flex: 1; min-width: 0; padding: .4rem; text-align: start; overflow-wrap: anywhere; }
.library-panel .library-icon { flex: none; min-width: 2.75rem; display: grid; place-items: center; }
.library-panel .icon { width: 1.1rem; height: 1.1rem; }
</style>
