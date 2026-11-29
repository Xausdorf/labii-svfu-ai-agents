<script setup>
import { onBeforeUnmount, onMounted, ref, watch } from "vue";
import Icon from "./Icon.vue";
import "../deck-themes.css";

const props = defineProps({
  items: { type: Array, default: () => [] },
});
const emit = defineEmits(["create", "open", "remove", "browse"]);
const browseButton = ref(null);
const track = ref(null), createButton = ref(null), previous = ref(false), next = ref(false);
const slideForms = new Intl.PluralRules("ru");
let observer;

function slideCount(slides) {
  const count = Array.isArray(slides) ? slides.length : Number(slides) || 0;
  const noun = { one: "слайд", few: "слайда", many: "слайдов" }[slideForms.select(count)] || "слайда";
  return count + " " + noun;
}
function updateScroll() {
  const el = track.value;
  previous.value = Boolean(el && el.scrollLeft > 2);
  next.value = Boolean(el && el.scrollLeft + el.clientWidth < el.scrollWidth - 2);
}
function scroll(direction) {
  const el = track.value;
  if (el) el.scrollBy({ left: direction * el.clientWidth * .85, behavior: "auto" });
}
function focusAdjacent(event) {
  if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
  if (!track.value) return;
  const selector = event.target.matches("[data-delete-presentation]") ? "[data-delete-presentation]" : "[data-open-presentation]";
  const buttons = [createButton.value, ...track.value.querySelectorAll(selector)];
  const index = buttons.indexOf(event.target);
  const target = { ArrowRight: index + 1, ArrowLeft: index - 1, Home: 0, End: buttons.length - 1 }[event.key];
  if (target === undefined || index === -1) return;
  event.preventDefault();
  buttons[Math.min(buttons.length - 1, Math.max(0, target))].focus();
}
function focusCard(index) {
  const cards = track.value?.querySelectorAll("[data-open-presentation]");
  const target = cards?.[Math.min(index, cards.length - 1)] || createButton.value;
  target?.focus();
}
defineExpose({ focusCard, browseButton });
function observe() {
  observer?.disconnect();
  if (track.value) observer?.observe(track.value);
  updateScroll();
}
onMounted(() => {
  if (typeof ResizeObserver !== "undefined") observer = new ResizeObserver(updateScroll);
  observe();
});
watch(() => props.items.length, observe, { flush: "post" });
onBeforeUnmount(() => observer?.disconnect());
</script>

<template>
  <section class="presentation-shelf" data-presentation-shelf aria-label="Презентации">
    <header class="shelf-heading">
      <h2>Презентации</h2>
      <button v-if="items.length" ref="browseButton" type="button" class="browse-decks" aria-label="Все презентации"
        aria-haspopup="dialog" @click="emit('browse')">Все</button>
      <div v-if="previous || next" class="shelf-arrows" role="group" aria-label="Прокрутка презентаций">
        <button type="button" aria-label="Предыдущие презентации" :aria-disabled="!previous" @click="previous && scroll(-1)"><i class="previous" /></button>
        <button type="button" aria-label="Следующие презентации" :aria-disabled="!next" @click="next && scroll(1)"><i /></button>
      </div>
    </header>
    <div class="shelf-body" @keydown="focusAdjacent">
      <button ref="createButton" class="create-deck glass-surface" type="button" data-create-presentation
        title="Создать презентацию" aria-label="Создать презентацию" aria-haspopup="dialog" @click="emit('create')">
        <Icon name="plus" /><span v-if="!items.length">Создать презентацию</span>
      </button>
      <ul v-if="items.length" ref="track" class="shelf-track" @scroll.passive="updateScroll">
        <li v-for="deck in items" :key="deck.id">
          <button class="deck-card" type="button" data-open-presentation :aria-label="deck.title + ', ' + slideCount(deck.slides)"
            :title="deck.title" :data-deck-theme="['cobalt','vermilion','meadow'].includes(deck.theme) ? deck.theme : 'cobalt'"
            @click="emit('open', deck.id)">
            <span class="deck-cover" aria-hidden="true">
              <span class="deck-cover-art"></span>
              <strong class="cover-title">{{ deck.title }}</strong>
            </span>
          </button>
          <div class="deck-footer">
            <span class="deck-caption" aria-hidden="true">{{ slideCount(deck.slides) }}</span>
            <button type="button" class="delete-deck" :data-delete-presentation="deck.id" aria-haspopup="dialog"
              :aria-label="'Удалить презентацию «' + deck.title + '»'" title="Удалить презентацию"
              @click="emit('remove', deck, $event.currentTarget)"><Icon name="trash" /></button>
          </div>
        </li>
      </ul>
    </div>
  </section>
</template>

<style scoped>
.presentation-shelf { min-width: 0; text-align: start; }
.shelf-heading { display: flex; align-items: center; gap: .75rem; min-height: 2.5rem; margin-bottom: .55rem; }
.shelf-heading h2 { margin: 0; font-size: 1.18rem; line-height: 1.22; font-weight: 610; letter-spacing: -.018em; }
.shelf-heading button {
  display: inline-grid; place-items: center; width: 2.35rem; height: 2.05rem;
  padding: 0; border: 0; border-radius: inherit; color: var(--ink); background: transparent;
}
.shelf-heading .browse-decks { width: auto; height: 2.75rem; padding-inline: .4rem;
  border-radius: var(--control-radius); color: var(--secondary); font: inherit; }
.shelf-arrows { display: flex; margin-inline-start: auto; padding: 1px; border: 1px solid var(--glass-edge);
  border-radius: 2rem; background: var(--control-surface); }
.shelf-arrows i { width: .5rem; height: .5rem; border: solid currentColor; border-width: 1.5px 1.5px 0 0; transform: rotate(45deg); }
.shelf-arrows .previous { transform: rotate(-135deg); }
.shelf-heading button:hover:not([aria-disabled="true"]) { background: var(--control-hover); color: var(--ink); }
.shelf-heading button[aria-disabled="true"] { opacity: .38; cursor: default; }
.shelf-body {
  container-type: inline-size; display: grid; grid-template-columns: clamp(2.875rem, 4vw, 3.5rem) minmax(0, 1fr);
  align-items: start; gap: var(--shelf-gap); --shelf-gap: .7rem;
  --card-width: clamp(9.5rem, 27cqi, 12.5rem); --tile-height: calc(var(--card-width) * 9 / 16);
}
.create-deck {
  display: flex; align-items: center; justify-content: center; width: 100%; height: var(--tile-height);
  padding: 0; border-radius: .72rem; color: var(--ink);
}
.create-deck .icon { width: 1.5rem; height: 1.5rem; stroke-width: 1.65; }
.create-deck:only-child {
  grid-column: 1 / -1; justify-self: start; width: var(--card-width); flex-direction: column; gap: .35rem;
  padding: .4rem; font-weight: 550; line-height: 1.2;
}
.create-deck:hover, .create-deck:focus-visible { border-color: var(--control-border); }
.shelf-track {
  display: grid; grid-auto-flow: column; grid-auto-columns: var(--card-width); align-items: stretch;
  gap: var(--shelf-gap); margin: 0; padding: 0; list-style: none; min-width: 0;
  overflow-x: auto; overscroll-behavior-x: contain; scroll-snap-type: x proximity;
  scrollbar-width: none;
}
.shelf-track::-webkit-scrollbar { display: none; }
.shelf-track li { min-width: 0; scroll-snap-align: start; }
.deck-card {
  display: flex; flex-direction: column; width: 100%; min-width: 0;
  margin: 0; padding: 0; border: 0; border-radius: .55rem; background: transparent; color: var(--ink); text-align: start;
}
.deck-card:focus-visible { outline-offset: -3px; }
.deck-cover {
  position: relative; isolation: isolate; display: flex; align-items: flex-start; overflow: hidden;
  width: 100%; aspect-ratio: 16 / 9; padding: .72rem; border-radius: .72rem;
  background: var(--deck-paper); color: var(--deck-ink);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--deck-ink) 14%, transparent);
}
.deck-card:focus-visible .deck-cover { outline: 2px solid var(--deck-ink); outline-offset: -4px; }
.cover-title {
  display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 3; overflow: hidden;
  position: relative; width: 100%; font-size: clamp(.95rem, 1.25vw, 1.08rem);
  font-weight: 610; line-height: 1.17; letter-spacing: -.014em; hyphens: auto;
}
.deck-caption { min-width: 0; font-size: .86rem; color: var(--secondary); }
.deck-footer { display: flex; align-items: center; justify-content: space-between; }
.delete-deck {
  display: grid; place-items: center; min-width: 2rem; min-height: 2rem; padding: 0;
  border: 0; border-radius: var(--control-radius); background: transparent; color: var(--secondary);
}
.delete-deck .icon { width: 1rem; height: 1rem; }
.delete-deck:hover, .delete-deck:focus-visible { color: var(--error); background: var(--control-hover); }
.delete-deck:focus-visible { outline-offset: -2px; }
.deck-card:hover .deck-cover { box-shadow: inset 0 0 0 2px color-mix(in srgb, var(--deck-ink) 56%, transparent); }

@media (prefers-reduced-motion: no-preference) { .shelf-track { scroll-behavior: smooth; } }
@media (pointer: coarse) { .shelf-heading button, .delete-deck { min-height: 44px; min-width: 44px; } }
:global([data-low-vision] .presentation-shelf .deck-cover) { border: 1px solid var(--stroke); background: var(--surface); color: var(--ink); }
:global([data-low-vision] .presentation-shelf .deck-card:focus-visible .deck-cover) { outline-color: var(--focus); }
:global([data-low-vision] .presentation-shelf .deck-cover-art) { display: none; }
@media (forced-colors: active) {
  .deck-cover, .create-deck, .shelf-arrows { border: 1px solid ButtonText; }
  .shelf-track { scrollbar-width: auto; }
  .shelf-track::-webkit-scrollbar { display: block; }
  .deck-cover-art { display: none; }
}
</style>
