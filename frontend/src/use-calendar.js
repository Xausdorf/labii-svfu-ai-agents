import { computed, ref, shallowRef, watch } from "vue";
import { weekStart } from "./calendar.js";

function useScheduleRequest(query, request) {
  const state = shallowRef({ lessons: [], loading: false, error: "" });
  const attempt = ref(0);
  watch([query, attempt], async ([params], _, onCleanup) => {
    let current = true;
    onCleanup(() => { current = false; });
    state.value = { lessons: [], loading: Boolean(params), error: "" };
    if (!params) return;
    try {
      const result = await request("/api/calendar?" + params);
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
  const range = ref(null);
  const hiddenGroups = ref([]);
  watch(today, (next, previous) => {
    if (opened.value && !range.value && next && day.value === previous) day.value = next;
  }, { flush: "sync" });
  const thisWeek = computed(() => today.value ? new URLSearchParams({ start: weekStart(today.value), days: 7 }).toString() : "");
  const selectedQuery = computed(() => {
    if (!opened.value || !day.value) return "";
    const params = new URLSearchParams(range.value || { start: weekStart(day.value), days: 7 });
    if (courseId.value) params.set("course_id", courseId.value);
    const query = params.toString();
    return query === thisWeek.value ? "" : query;
  });
  const preview = useScheduleRequest(thisWeek, request);
  const filtered = useScheduleRequest(selectedQuery, request);
  const result = computed(() => (selectedQuery.value ? filtered : preview).state.value);
  const previewLessons = computed(() => preview.state.value.lessons.filter(
    lesson => !hiddenGroups.value.includes(lesson.group || "")
  ));

  function open() {
    if (!today.value) return;
    day.value = range.value?.start || today.value;
    opened.value = true;
    if (preview.state.value.error) preview.retry();
  }

  return { opened, day, courseId, range, hiddenGroups, open, result, previewLessons, previewState: preview.state, retryPreview: preview.retry,
    refresh() {
      preview.retry();
      if (selectedQuery.value) filtered.retry();
    },
    retry() { (selectedQuery.value ? filtered : preview).retry(); } };
}
