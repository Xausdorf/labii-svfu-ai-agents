<script setup>
import { nextTick, onMounted, onUnmounted, ref } from "vue";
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
});
const decks = ref([]), editing = ref(null), error = ref("");
const composing = ref(false);
const shelf = ref(null), removal = ref(null), saving = ref(false), announcement = ref("");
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

function open(deck = null) {
  opener = document.activeElement;
  focusIndex = decks.value.indexOf(deck);
  original = deck;
  error.value = "";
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
  else shelf.value?.focusCard(focusIndex);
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
  persist(deck);
  composing.value = false;
  editing.value = deck;
}
async function save(deck) {
  if (await persist(deck)) close();
}
</script>

<template>
  <div class="presentation-library">
    <PresentationShelf ref="shelf" :items="decks" @create="open()" @remove="askRemove"
      @open="id => open(decks.find(deck => deck.id === id))" />
    <p v-if="error && !editing" role="alert">{{ error }}</p>
    <PresentationBrief v-if="composing" :models="models" :model-id="modelId" :generate="generate"
      @ready="showGenerated" @close="close" />
    <PresentationEditor v-if="editing" :key="editing.id" :deck="editing" :error="error" :saving="saving" @saved="save" @close="close" />
    <HistoryActionDialog v-if="removal" :action="removal" :submit="remove" @cancel="close" @done="close" />
    <span class="sr-only" role="status">{{ announcement }}</span>
  </div>
</template>

<style scoped>
.presentation-library {
  flex: none; width: min(var(--column), calc(100% - 2 * var(--gutter))); min-width: 0;
  margin: 0 auto clamp(1.65rem, 4.5vh, 2.75rem);
}
.presentation-library > p { color: var(--error); }
</style>
