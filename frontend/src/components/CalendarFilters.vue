<script setup>
import { computed, ref, watch } from "vue";
import { rangeLength, shiftDay, weekStart } from "../calendar.js";

const props = defineProps({ courses: Array, courseId: String, range: Object, day: String, today: String });
const emit = defineEmits(["course", "period"]);
const draft = ref(null), error = ref("");
const options = computed(() => {
  const byId = new Map(), nameCounts = new Map();
  for (const { id, name, group } of props.courses) {
    if (!id || !name) continue;
    if (!byId.has(id)) {
      byId.set(id, { id, name, groups: new Set() });
      nameCounts.set(name, (nameCounts.get(name) || 0) + 1);
    }
    if (group) byId.get(id).groups.add(group);
  }
  const rows = [...byId.values()].map(({ id, name, groups }) => ({
    id, label: nameCounts.get(name) > 1 && groups.size ? name + " · " + [...groups].join(", ") : name,
  }));
  const labelCounts = new Map();
  for (const { label } of rows) labelCounts.set(label, (labelCounts.get(label) || 0) + 1);
  for (const row of rows) if (labelCounts.get(row.label) > 1) row.label += " · " + row.id;
  return rows.sort((a, b) => a.label.localeCompare(b.label, "ru", { numeric: true }));
});
const mode = computed(() => {
  if (draft.value) return "dates";
  if (!props.range) return "week";
  if (props.range.start === props.range.end) {
    if (props.range.start === props.today) return "today";
    if (props.range.start === shiftDay(props.today, 1)) return "tomorrow";
  }
  return "dates";
});
function sync() {
  draft.value = null;
  error.value = "";
  if (mode.value === "dates") draft.value = { ...props.range };
}
watch(() => [props.range, props.today, props.day], sync, { immediate: true });

function choose(value) {
  error.value = "";
  if (value === "dates") {
    const start = weekStart(props.day);
    draft.value = { ...(props.range || { start, end: shiftDay(start, 6) }) };
    return;
  }
  draft.value = null;
  const day = value === "tomorrow" ? shiftDay(props.today, 1) : props.today;
  emit("period", value === "week" ? null : { start: day, end: day }, value === "week" ? props.day : day);
}
function apply() {
  const { start, end } = draft.value;
  const count = rangeLength(start, end);
  if (!Number.isInteger(count) || count < 1 || count > 366) {
    error.value = count < 1 ? "Конец периода должен быть не раньше начала." : "Выберите период до 366 дней.";
    return;
  }
  error.value = "";
  emit("period", { start, end }, start);
}
</script>

<template>
  <div class="calendar-fields">
    <label>Курс
      <select :value="courseId" @change="emit('course', $event.target.value)">
        <option value="">Все курсы</option>
        <option v-for="course in options" :key="course.id" :value="course.id">{{ course.label }}</option>
      </select>
    </label>
    <label>Период
      <select :value="mode" @change="choose($event.target.value)">
        <option value="week">За неделю</option>
        <option value="today">Сегодня</option>
        <option value="tomorrow">Завтра</option>
        <option value="dates">Диапазон дат</option>
      </select>
    </label>
    <form v-if="draft" class="date-fields" @submit.prevent="apply" @input="error = ''">
      <label>С <input v-model="draft.start" type="date" required min="0001-01-01" max="9999-12-31" aria-label="Начало периода" /></label>
      <label>По <input v-model="draft.end" type="date" required min="0001-01-01" max="9999-12-31" aria-label="Конец периода" /></label>
      <p v-if="error" role="alert">{{ error }}</p>
      <button type="submit">Применить даты</button>
    </form>
  </div>
</template>

<style scoped>
.calendar-fields, .calendar-fields label, .date-fields { display: grid; min-width: 0; gap: .38rem; }
.calendar-fields { gap: .85rem; }
.calendar-fields label { font-size: .875rem; font-weight: 610; color: var(--secondary); }
.calendar-fields :is(select, input), .date-fields button {
  box-sizing: border-box; width: 100%; min-width: 0; min-height: 2.45rem; padding: .3rem .6rem;
  font: inherit; font-size: .96rem; font-weight: 480; color: var(--ink);
  border: 1px solid var(--control-border); border-radius: var(--control-radius); background: var(--control-surface);
}
.calendar-fields option { background: var(--surface); color: var(--ink); }
.date-fields { gap: .5rem; }
.date-fields label { grid-template-columns: 1.35rem minmax(0, 1fr); align-items: center; }
.date-fields input { font-variant-numeric: tabular-nums; }
.date-fields button { cursor: pointer; }
.date-fields button:hover { background: var(--control-hover); }
.date-fields p { margin: 0; font-size: .9rem; color: var(--error); }
</style>
