<script setup>
import { nextTick, onMounted, onUnmounted, ref } from "vue";
import { generatedPresentation, presentationPrefix, readPresentations, writePresentation } from "../presentation-drafts.js";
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
let opener;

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
  error.value = "";
  editing.value = deck;
  composing.value = !deck;
}
async function close() {
  editing.value = null;
  composing.value = false;
  error.value = "";
  await nextTick();
  if (opener?.isConnected) opener.focus({ preventScroll: true });
}
function persist(deck) {
  try {
    const saved = writePresentation(localStorage, props.owner, deck);
    decks.value = [saved, ...decks.value.filter(item => item.id !== deck.id)];
    return true;
  } catch {
    error.value = "Не удалось сохранить черновик. Проверьте свободное место и разрешение браузера на хранение данных.";
    return false;
  }
}
function showGenerated(result) {
  const deck = generatedPresentation(result, decks.value.length);
  persist(deck);
  composing.value = false;
  editing.value = deck;
}
function save(deck) {
  if (persist(deck)) close();
}
</script>

<template>
  <div class="presentation-library">
    <PresentationShelf :items="decks" @create="open()"
      @open="id => open(decks.find(deck => deck.id === id))" />
    <p v-if="error && !editing" role="alert">{{ error }}</p>
    <PresentationBrief v-if="composing" :models="models" :model-id="modelId" :generate="generate"
      @ready="showGenerated" @close="close" />
    <PresentationEditor v-if="editing" :key="editing.id" :deck="editing" :error="error" @saved="save" @close="close" />
  </div>
</template>

<style scoped>
.presentation-library {
  flex: none; width: min(var(--column), calc(100% - 2 * var(--gutter))); min-width: 0;
  margin: 0 auto clamp(1.65rem, 4.5vh, 2.75rem);
}
.presentation-library > p { color: var(--error); }
</style>
