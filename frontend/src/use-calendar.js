import { computed, ref, shallowRef, watch } from "vue";
import { weekStart } from "./calendar.js";

function useLessonWeek(start, request) {
  const state = shallowRef({ lessons: [], loading: false, error: "" });
  const attempt = ref(0);
  watch([start, attempt], async ([week], _, onCleanup) => {
    let current = true;
    onCleanup(() => { current = false; });
    state.value = { lessons: [], loading: Boolean(week), error: "" };
    if (!week) return;
    try {
      const result = await request("/api/calendar?start=" + week + "&days=7");
      if (current) state.value = { lessons: result.lessons, loading: false, error: "" };
    } catch (cause) {
      if (current) state.value = { lessons: [], loading: false, error: cause.message };
    }
  }, { immediate: true });
  return { state, retry() { attempt.value++; } };
}

export function useCalendar(request, today) {
  const opened = ref(false);
  const day = ref("");
  const courseId = ref("");
  const group = ref("");
  watch(today, (next, previous) => {
    if (opened.value && next && day.value === previous) day.value = next;
  }, { flush: "sync" });
  const thisWeek = computed(() => today.value ? weekStart(today.value) : "");
  const otherWeek = computed(() => {
    if (!opened.value || !day.value) return "";
    const week = weekStart(day.value);
    return week === thisWeek.value ? "" : week;
  });
  const preview = useLessonWeek(thisWeek, request);
  const away = useLessonWeek(otherWeek, request);
  const result = computed(() => (otherWeek.value ? away : preview).state.value);
  const lessons = computed(() => result.value.lessons.filter(lesson =>
    (!courseId.value || lesson.course_id === courseId.value)
    && (!group.value || lesson.group === group.value)));

  function open() {
    if (!today.value) return;
    day.value = today.value;
    courseId.value = "";
    group.value = "";
    opened.value = true;
    if (preview.state.value.error) preview.retry();
  }

  return { opened, day, courseId, group, open, lessons, result,
    previewLessons: computed(() => preview.state.value.lessons),
    retry() { (otherWeek.value ? away : preview).retry(); } };
}
