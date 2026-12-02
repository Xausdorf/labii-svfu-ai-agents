<script setup>
import { onMounted, onUnmounted, ref } from "vue";
import Icon from "./Icon.vue";

const system = window.matchMedia("(prefers-color-scheme: dark)");
const root = document.documentElement;
const dark = ref(false);
const lowVision = ref(root.hasAttribute("data-low-vision"));

function sync() {
  dark.value = root.dataset.theme ? root.dataset.theme === "dark" : system.matches;
  document.querySelector('meta[name="theme-color"]').content = getComputedStyle(root).backgroundColor;
}

function toggle() {
  root.dataset.theme = dark.value ? "light" : "dark";
  try { localStorage.setItem("teaching-assistant.theme", root.dataset.theme); }
  catch { /* The preference remains active on this page. */ }
  sync();
}

function toggleLowVision() {
  lowVision.value = !lowVision.value;
  root.toggleAttribute("data-low-vision", lowVision.value);
  try { localStorage.setItem("teaching-assistant.low-vision", lowVision.value ? "on" : "off"); }
  catch { /* The setting stays active until the page reloads. */ }
  sync();
}

onMounted(() => {
  sync();
  system.addEventListener("change", sync);
});
onUnmounted(() => system.removeEventListener("change", sync));
</script>

<template>
  <button type="button" class="low-vision-toggle" aria-label="Версия для слабовидящих" title="Версия для слабовидящих" :aria-pressed="lowVision" @click="toggleLowVision">
    <svg class="vision-check" viewBox="0 0 20 20" aria-hidden="true">
      <rect x="2.5" y="2.5" width="15" height="15" rx="3" />
      <path v-if="lowVision" d="m6 10 2.6 2.7 5.5-5.6" />
    </svg>
    <span class="vision-label">Для слабовидящих</span><span class="vision-short">Крупный текст</span>
    <span class="vision-symbol" aria-hidden="true">Аа</span>
  </button>
  <button type="button" class="theme-toggle" aria-label="Тёмная тема" :aria-pressed="dark"
    :title="dark ? 'Включить светлую тему' : 'Включить тёмную тему'" @click="toggle">
    <Icon :name="dark ? 'sun' : 'moon'" />
  </button>
</template>

<style scoped>
.low-vision-toggle {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: .375rem;
  min-width: 0;
  min-height: 2.75rem;
  padding: .35rem .65rem;
  border: 1px solid transparent;
  border-radius: 999px;
  background: transparent;
  color: var(--secondary);
  font-weight: 550;
  line-height: 1.25;
}
.low-vision-toggle span { white-space: nowrap; }
.vision-short { display: none; }
.vision-symbol { display: none; font-size: 1.1rem; letter-spacing: -.04em; }
.vision-check {
  width: 1.05rem; height: 1.05rem; flex: none;
  fill: none; stroke: currentColor; stroke-width: 1.65;
  stroke-linecap: round; stroke-linejoin: round;
}
.low-vision-toggle:hover, .theme-toggle:hover { color: var(--ink); background: var(--control-hover); }
.low-vision-toggle[aria-pressed="true"] { border-color: var(--stroke); background: var(--user-fill); color: var(--ink); }
.theme-toggle { flex: none; border-radius: 50%; }
.low-vision-toggle:focus-visible, .theme-toggle:focus-visible { outline-offset: -3px; }
@media (max-width: 25rem) {
  .low-vision-toggle { gap: .25rem; padding-inline: .4rem; }
  .vision-label { display: none; }
  .vision-short { display: inline; }
}
</style>
