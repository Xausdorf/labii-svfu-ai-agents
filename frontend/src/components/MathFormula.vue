<script setup>
import { computed } from "vue";
import katex from "katex";
import "katex/dist/katex.min.css";

const props = defineProps({
  source: { type: String, required: true },
  display: Boolean,
  raw: String,
});

const markup = computed(() => {
  if (props.source.length > 4096 || !props.source.trim()) return null;
  try {
    return katex.renderToString(props.source, {
      displayMode: props.display,
      output: "htmlAndMathml",
      trust: false,
      throwOnError: true,
      strict: "error",
      maxExpand: 500,
      maxSize: 16,
    });
  } catch {
    return null;
  }
});
</script>

<template>
  <span class="math-formula" :class="{ 'math-display': display, 'math-fallback': markup === null }">
    <span v-if="markup !== null" v-html="markup"></span>
    <template v-else>{{ raw ?? source }}</template>
  </span>
</template>

<style scoped>
.math-formula {
  display: inline-block;
  max-inline-size: 100%;
  overflow-x: auto;
  overflow-wrap: normal;
  vertical-align: middle;
  color: inherit;
  line-height: 1.2;
  white-space: normal;
}
.math-formula :deep(.katex) { font-size: 1.1em; }
.math-display { display: block; padding-block: .25em; }
.math-display :deep(.katex-display) { inline-size: max-content; min-inline-size: 100%; margin: 0; }
.math-fallback {
  display: inline;
  line-height: inherit;
  vertical-align: baseline;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.math-display.math-fallback { display: block; }
</style>
