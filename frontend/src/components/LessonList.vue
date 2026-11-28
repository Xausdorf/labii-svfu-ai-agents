<script setup>
defineProps({ lessons: { type: Array, required: true } });
const emit = defineEmits(["open"]);
const clock = new Intl.DateTimeFormat("ru-RU", { timeZone: "Asia/Yakutsk", hour: "2-digit", minute: "2-digit" });
const day = new Intl.DateTimeFormat("ru-RU", { timeZone: "Asia/Yakutsk", day: "numeric", month: "long", weekday: "long" });
const time = (date) => clock.format(new Date(date));

function openLesson(lesson) {
  const schedule = day.format(new Date(lesson.start)) + ", " + time(lesson.start) + "–" + time(lesson.end);
  emit("open", {
    title: lesson.topic,
    section: lesson.course + " · " + lesson.group,
    text: schedule + " · " + lesson.kind + (lesson.room ? ", аудитория " + lesson.room : ""),
    course: lesson.course_id,
  });
}
</script>

<template>
  <div class="lesson-list">
    <button v-for="lesson in lessons" :key="lesson.start + lesson.course_id + lesson.group"
      type="button" class="lesson-row" :data-course-id="lesson.course_id" @click="openLesson(lesson)">
      <span class="lesson-time"><strong>{{ time(lesson.start) }}</strong><small>{{ time(lesson.end) }}</small></span>
      <span class="lesson-marker"></span>
      <span class="lesson-info">
        <strong class="lesson-title">{{ lesson.topic }}</strong>
        <span class="lesson-meta">{{ [lesson.course, lesson.group, lesson.room].filter(Boolean).join(" · ") }}</span>
      </span>
      <span class="lesson-kind">{{ lesson.kind.charAt(0).toUpperCase() + lesson.kind.slice(1) }}</span>
    </button>
    <p v-if="!lessons.length" class="empty-state">На этот день занятий нет.</p>
  </div>
</template>
