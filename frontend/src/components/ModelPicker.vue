<script setup>
defineProps({ models: Array, modelId: String, disabled: Boolean });
const emit = defineEmits(["select"]);
</script>

<template>
  <select v-if="models?.length > 1" class="model-picker" aria-label="Модель ответа"
    :value="modelId" :disabled="disabled" @change="emit('select', $event.target.value)">
    <option v-for="model in models" :key="model.id" :value="model.id">{{ model.label }}</option>
  </select>
</template>

<style scoped>
.model-picker {
  grid-area: model; justify-self: start; min-height: 2.75rem; min-width: 0; max-width: 100%;
  margin: 0 .4rem .5rem 0; padding: .35rem .6rem; border: 0; border-radius: var(--control-radius);
  color: var(--secondary); background: transparent; font: inherit; font-size: .925rem; cursor: pointer;
}
.model-picker:hover:enabled { color: var(--ink); background: var(--control-hover); }
.model-picker:disabled { cursor: default; }
option { color: var(--ink); background: var(--surface); }
@supports (appearance: base-select) {
  .model-picker, .model-picker::picker(select) { appearance: base-select; }
  .model-picker { align-items: center; gap: .55rem; }
  .model-picker::picker-icon { color: var(--secondary); font-size: .75rem; }
  .model-picker::picker(select) {
    padding: .25rem; margin-block: .2rem; min-width: max-content;
    border: 1px solid var(--control-border); border-radius: var(--control-radius);
    background: var(--surface); color: var(--ink); box-shadow: var(--glass-shadow);
  }
  option { min-height: 2.75rem; padding: .45rem .7rem; border-radius: .6rem; }
  option:hover, option:focus-visible { background: var(--control-hover); }
  option:checked { color: var(--accent); }
}
</style>
