<script setup>
import { onUnmounted, ref } from "vue";
import Icon from "./Icon.vue";

const props = defineProps({ text: { type: String, required: true } });
const status = ref("");
let timer;
async function copy() {
  clearTimeout(timer);
  try {
    await navigator.clipboard.writeText(props.text);
    status.value = "Скопировано";
  } catch {
    status.value = "Браузер не разрешил копирование.";
  }
  timer = setTimeout(() => { status.value = ""; }, 3200);
}
onUnmounted(() => clearTimeout(timer));
</script>

<template>
  <div class="reply-copy">
    <button type="button" aria-label="Скопировать ответ" title="Скопировать ответ" @click="copy">
      <Icon :name="status === 'Скопировано' ? 'check' : 'copy'" />
    </button>
    <span role="status">{{ status }}</span>
  </div>
</template>

<style scoped>
.reply-copy { display: flex; align-items: center; gap: .45rem; margin-top: .45rem; color: var(--secondary); font-size: .9rem; }
button {
  display: grid; place-items: center; width: 2.25rem; height: 2.25rem; margin-inline-start: -.45rem;
  padding: 0; background: transparent; border: 0; border-radius: var(--control-radius);
}
button .icon { width: 1.04rem; height: 1.04rem; }
button:is(:hover, :focus-visible) { color: var(--ink); background: var(--control-hover); }
@media (any-pointer: coarse) { button { width: 2.75rem; height: 2.75rem; } }
</style>
