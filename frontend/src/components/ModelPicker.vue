<script setup>
import { workstationModel } from "../chat-models.js";

defineProps({ models: Array, modelId: String, disabled: Boolean, field: Boolean });
const emit = defineEmits(["select"]);
</script>

<template>
  <select v-if="models?.length > 1" class="choice-select" :class="{ 'model-picker': !field }" :aria-label="field ? undefined : 'Модель ответа'"
    :value="modelId" :disabled="disabled" @change="emit('select', $event.target.value)">
    <option v-if="modelId === workstationModel && !models.some(model => model.id === modelId)" :value="modelId" disabled>Локальная модель недоступна</option>
    <option v-for="model in models" :key="model.id" :value="model.id">{{ model.label }}</option>
  </select>
  <span v-else-if="models?.length === 1" :class="{ 'model-picker model-label': !field }">{{ models[0].label }}</span>
</template>

<style scoped>
.model-picker {
  grid-area: model; justify-self: start; min-height: 2.75rem; min-width: 0; max-width: 100%;
  margin: 0 .4rem .5rem 0; padding: .35rem .6rem; border: 0; border-radius: var(--control-radius);
  color: var(--secondary); background: transparent; font: inherit; font-size: .925rem; cursor: pointer;
}
.model-picker:hover:enabled { color: var(--ink); background: var(--control-hover); }
.model-picker:disabled { cursor: default; }
.model-label { display: inline-flex; align-items: center; cursor: default; }
@supports (appearance: base-select) {
  .model-picker { align-items: center; gap: .55rem; }
  .model-picker::picker-icon { color: var(--secondary); font-size: .75rem; }
  .model-picker::picker(select) { min-width: max-content; }
}
</style>
