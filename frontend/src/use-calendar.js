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
  const hiddenGroups = ref([]);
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
  const previewLessons = computed(() => preview.state.value.lessons.filter(
    lesson => !hiddenGroups.value.includes(lesson.group || "")
  ));

  function open() {
    if (!today.value) return;
    day.value = today.value;
    opened.value = true;
    if (preview.state.value.error) preview.retry();
  }

  return { opened, day, hiddenGroups, open, result, previewLessons, previewState: preview.state, retryPreview: preview.retry,
    refresh() {
      preview.retry();
      if (otherWeek.value) away.retry();
    },
    retry() { (otherWeek.value ? away : preview).retry(); } };
}
