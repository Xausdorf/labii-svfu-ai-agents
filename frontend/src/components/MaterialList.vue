<script setup>
import Icon from "./Icon.vue";

defineProps({
  fragments: { type: Array, required: true },
  courses: { type: Array, required: true },
});
defineEmits(["open"]);
</script>

<template>
  <div class="material-grid">
    <button v-for="fragment in fragments" :key="fragment.source_id" type="button" class="material-card"
      :data-course-id="fragment.course_id" @click="$emit('open', fragment)">
      <span class="material-icon"><Icon name="file" /></span>
      <span class="material-info">
        <strong class="material-title">{{ fragment.document }}</strong>
        <span class="material-section">{{ fragment.section }} · {{ courses.find(c => c.id === fragment.course_id)?.name }}</span>
      </span>
      <span class="material-open"><Icon name="chevron-right" /></span>
    </button>
    <p v-if="!fragments.length" class="empty-state">Для этого курса пока нет материалов.</p>
  </div>
</template>
