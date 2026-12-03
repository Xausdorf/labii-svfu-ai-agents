<script setup>
import { dialogBackdrop } from "../dialog-backdrop.js";
import { computed, nextTick, onMounted, onUnmounted, ref } from "vue";
import Icon from "./Icon.vue";
import PresentationActions from "./PresentationActions.vue";
import { deletePresentation, presentationPrefix, presentationsForSubject, PresentationConflict, readPresentations, writePresentation } from "../presentation-drafts.js";
import HistoryActionDialog from "./HistoryActionDialog.vue";
import PresentationBrief from "./PresentationBrief.vue";
import PresentationEditor from "./PresentationEditor.vue";
import PresentationShelf from "./PresentationShelf.vue";

const props = defineProps({
  owner: { type: String, required: true },
  guest: Boolean, models: Array, modelId: String,
  subjects: { type: Array, required: true },
  subjectId: { type: String, default: null },
  serverDecks: { type: Array, required: true },
  createChat: { type: Function, required: true },
  removeChat: { type: Function, required: true },
  compact: Boolean,
});
const decks = ref([]), editing = ref(null), error = ref("");
const emit = defineEmits(["open-chat", "login"]);
const visibleDecks = computed(() => presentationsForSubject([...props.serverDecks, ...decks.value], props.subjectId)
  .sort((a, b) => String(b.updatedAt || "").localeCompare(String(a.updatedAt || "")) || a.title.localeCompare(b.title, "ru")));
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
  if (!deck && props.guest) { emit("login"); return; }
  if (deck?.chatId) {
    emit("open-chat", deck.chatId);
    return;
  }
  opener = document.activeElement;
  focusIndex = visibleDecks.value.indexOf(deck);
  original = deck;
  error.value = "";
  announcement.value = "";
  editing.value = deck;
  composing.value = !deck;
}
function askRemove(deck, button) {
  opener = button;
  focusIndex = visibleDecks.value.indexOf(deck);
  error.value = "";
  announcement.value = "";
  removal.value = { kind: "delete-presentation", title: deck.title, deck, linkedChat: Boolean(deck.chatId) };
}
async function remove(action) {
  if (action.deck.chatId) {
    await props.removeChat(action.deck.chatId);
    announcement.value = "Презентация «" + action.title + "» удалена.";
    return;
  }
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
async function save(deck) {
  if (await persist(deck)) {
    await close();
    announcement.value = "Сохранено в этом браузере.";
  }
}
</script>

<template>
  <div v-if="!guest || visibleDecks.length" class="presentation-library" :class="{ 'is-compact': compact }">
    <button ref="entry" type="button" class="library-entry deck-action" aria-haspopup="dialog" @click="browse">
      <span>Презентации</span><i aria-hidden="true" />
    </button>
    <PresentationShelf ref="shelf" :items="visibleDecks" @browse="browse" @create="open()" @remove="askRemove"
      @open="id => open(visibleDecks.find(deck => deck.id === id))" />
    <dialog v-if="browsing" ref="library" class="library-dialog glass-surface" aria-labelledby="deck-library-heading"
      v-on="dialogBackdrop" @cancel.prevent="closeLibrary">
      <div class="library-panel">
        <header><h2 id="deck-library-heading" class="deck-dialog-title" tabindex="-1" autofocus>Презентации</h2>
          <button type="button" class="deck-action deck-action--icon" aria-label="Закрыть библиотеку" @click="closeLibrary"><Icon name="close" /></button>
        </header>
        <button type="button" class="library-create deck-action deck-action--primary" data-library-create @click="open()"><Icon name="plus" />Создать презентацию</button>
        <p v-if="!visibleDecks.length">{{ subjectId ? "В этом предмете пока нет презентаций." : "Здесь появятся сохранённые презентации." }}</p>
        <ul v-else>
          <li v-for="deck in visibleDecks" :key="deck.id">
            <button type="button" data-library-card @click="open(deck)">
              <span class="library-cover" aria-hidden="true" :data-deck-theme="deck.theme"><span class="deck-cover-art"></span></span>
              <span>{{ deck.title }}</span>
            </button>
            <PresentationActions :deck="deck" @remove="askRemove(deck, $event)" />
          </li>
        </ul>
        <p v-if="announcement" class="library-status" role="status">{{ announcement }}</p>
      </div>
    </dialog>
    <p v-if="error && !editing" role="alert">{{ error }}</p>
    <PresentationBrief v-if="composing" :models="models" :model-id="modelId" :subjects="subjects" :subject-id="subjectId"
      :create-chat="createChat" @close="close" />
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
.library-entry { display: none; gap: .65rem; min-height: 2.75rem; padding: .4rem 1rem; }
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
.library-panel { padding: clamp(1.1rem, 3.5vw, 1.8rem); }
.library-panel header, .library-panel li { display: flex; align-items: center; gap: .5rem; justify-content: space-between; }
.library-create { margin: 1rem 0 .45rem; }
.library-panel ul { list-style: none; margin: .7rem 0 0; padding: 0; }
.library-panel li { padding-block: .2rem; border-top: 1px solid var(--glass-divider); }
.library-panel [data-library-card] {
  display: flex; align-items: center; gap: .85rem; flex: 1; min-width: 0; min-height: 3.5rem; padding: .35rem;
  border: 0; border-radius: .75rem; background: transparent; color: var(--ink);
  font: inherit; font-weight: 500; text-align: start; overflow-wrap: anywhere;
}
.library-panel [data-library-card]:hover { color: var(--accent); background: var(--control-hover); }
.library-cover { position: relative; flex: none; width: 3.5rem; aspect-ratio: 16 / 9; overflow: hidden;
  background: var(--deck-paper, var(--control-surface)); border: 1px solid var(--glass-divider); border-radius: .4rem; }
.library-panel .icon { width: 1.1rem; height: 1.1rem; }
:global([data-low-vision] .library-cover) { display: none; }
</style>
