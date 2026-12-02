<script setup>
import { computed } from "vue";
import { clock, currentMinute, daysFrom, formatDay, weekStart } from "../calendar.js";
import { calendarLayout } from "../calendar-layout.js";
import { subjectHue } from "../calendar-colors.js";
import Icon from "./Icon.vue";

const props = defineProps({
  today: { type: String, default: "" },
  now: { type: String, default: "" },
  lessons: { type: Array, default: () => [] },
  collapsed: Boolean,
  loading: Boolean, error: String,
});
const emit = defineEmits(["open", "retry"]);
const weekdays = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];
const windowMinutes = 6 * 60;
const preview = computed(() => {
  if (props.loading || props.error || props.collapsed || !/^\d{4}-\d{2}-\d{2}$/.test(props.today)) return null;
  const date = new Date(props.today + "T00:00:00Z");
  if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== props.today) return null;
  const current = currentMinute(props.today, props.now);
  const firstHour = Math.max(0, Math.min(18, Math.floor((current ?? 8 * 60) / 60) - 1));
  const start = firstHour * 60, end = start + windowMinutes;
  const { columns } = calendarLayout(daysFrom(weekStart(props.today), 7), props.lessons);
  return {
    start, end, current, todayColumn: date.getUTCDay() || 7, hours: [firstHour, firstHour + 2, firstHour + 4, firstHour + 6],
    columns: columns.map(({ day, events }) => ({ day, events: events.filter(slot => slot.to > start && slot.from < end) })),
  };
});
function position(minutes) {
  return (minutes - preview.value.start) / windowMinutes * 100 + "%";
}
function slotStyle(slot) {
  const from = Math.max(slot.from, preview.value.start), to = Math.min(slot.to, preview.value.end);
  return {
    "--subject-hue": subjectHue(slot.lesson),
    top: position(from), height: (to - from) / windowMinutes * 100 + "%",
    insetInlineStart: slot.lane / slot.lanes * 100 + "%", width: 100 / slot.lanes + "%",
  };
}
function tickClass(hour) {
  if (preview.value.current === null) return;
  // The clock sits on the axis. Let it replace a nearly coincident tick;
  // for neighboring labels, keep the tick and place its text away from the clock.
  const delta = hour * 60 - preview.value.current;
  if (Math.abs(delta) < 45) return "covered-tick";
  if (Math.abs(delta) < 90) return delta < 0 ? "raise-tick" : "lower-tick";
}
function lessonLabel(slot) {
  return [clock(slot.from) + "–" + clock(slot.to), slot.lesson.course, slot.lesson.group].filter(Boolean).join(" · ");
}
const description = computed(() => {
  if (!preview.value) return undefined;
  const today = formatDay(props.today, { day: "numeric", month: "long" });
  const { columns, start, end, current } = preview.value;
  const schedule = columns.filter(column => column.events.length).map(({ day, events }) => {
    return formatDay(day, { weekday: "long", day: "numeric", month: "long" }) + " — " + events.map(lessonLabel).join(", ");
  });
  const now = current === null ? "" : ", " + clock(current);
  return "Сегодня " + today + now + ". Показано время Якутска с " + clock(start) + " до " + clock(end) + "."
    + (schedule.length ? " " + schedule.join(". ") + "." : "");
});
function open(event) {
  event.currentTarget.focus({ preventScroll: true });
  emit("open");
}
</script>

<template>
  <button type="button" class="calendar-shortcut" :class="{ 'has-preview': preview }" data-open-calendar
    :aria-label="error ? 'Календарь: расписание недоступно' : loading ? 'Календарь: загружаем расписание' : 'Календарь'" aria-haspopup="dialog"
    :aria-description="description" :title="collapsed ? 'Календарь' : undefined" @click="open">
    <span class="calendar-heading" aria-hidden="true">
      <span class="calendar-icon"><Icon name="calendar" /></span>
      <span v-if="preview && preview.current !== null" class="header-clock" data-mini-clock title="По Якутску">Сейчас {{ clock(preview.current) }}</span>
      <span v-else-if="!collapsed && (loading || error)" class="mini-state">{{ error ? "Расписание недоступно" : "Загружаем расписание…" }}</span>
      <span v-else-if="collapsed && error" class="error-mark">!</span>
    </span>
    <span v-if="preview" class="calendar-week" data-mini-calendar aria-hidden="true">
      <span class="week-headings">
        <span v-for="({ day }, i) in preview.columns" :key="day" class="week-day">
          <span class="weekday">{{ weekdays[i] }}</span>
          <time :datetime="day" :class="{ today: day === today }">{{ Number(day.slice(-2)) }}</time>
        </span>
      </span>
      <span class="hour-axis">
        <span v-for="hour in preview.hours" :key="hour" :data-mini-hour="hour" :class="tickClass(hour)"
          :style="{ top: position(hour * 60) }">{{ clock(hour * 60) }}</span>
      </span>
      <span class="week-chart">
        <span v-for="hour in preview.hours" :key="hour" class="hour-guide" :style="{ top: position(hour * 60) }"></span>
        <span v-for="column in preview.columns" :key="column.day" class="day-track" :data-mini-day="column.day">
          <span v-for="slot in column.events" :key="slot.key" class="busy-slot calendar-subject-color" :data-mini-slot="slot.key" :style="slotStyle(slot)" :title="lessonLabel(slot)"></span>
        </span>
        <span v-if="preview.current !== null" class="calendar-now-line mini-now" data-mini-now :style="{ top: position(preview.current) }">
          <span class="now-label" data-mini-now-label>{{ clock(preview.current) }}</span>
          <span class="calendar-today-line" data-mini-today-line :data-day="today" :style="{ gridColumn: preview.todayColumn }"></span>
        </span>
      </span>
    </span>
  </button>
  <button v-if="error && !collapsed" type="button" class="mini-retry" @click="emit('retry')">Повторить загрузку</button>
</template>

<style scoped>
.calendar-shortcut { position: relative; display: block; width: 100%; min-height: var(--icon-target); padding: 0; text-align: start; }
.calendar-shortcut, .mini-retry { border: 0; border-radius: var(--control-radius); color: var(--ink); background: transparent; font: inherit; }
.calendar-shortcut:hover, .mini-retry:hover { background: var(--control-hover); }
.mini-state { color: var(--secondary); font-size: .9rem; }
.mini-retry { display: block; padding: .3rem .5rem; margin-inline-start: var(--icon-target); color: var(--ink); font: inherit; text-decoration: underline; text-underline-offset: .16em; }
.error-mark { position: absolute; inset: .05rem .15rem auto auto; font-weight: 700; color: var(--error); }
.calendar-heading { display: flex; align-items: center; min-height: var(--icon-target); }
.has-preview .calendar-heading { min-height: 1.8rem; }
.calendar-icon { display: grid; place-items: center; width: var(--icon-target); color: var(--accent); }
.calendar-icon .icon { width: 1.23rem; height: 1.23rem; }
.header-clock { color: var(--secondary); font-size: .86rem; font-weight: 550; font-variant-numeric: tabular-nums; }
.calendar-week {
  --axis-gap: .4rem;
  display: grid; grid-template-columns: max-content minmax(0, 1fr); grid-template-rows: auto clamp(3.75rem, 8.5vh, 4.625rem);
  gap: .45rem var(--axis-gap); padding: .25rem .5rem .85rem .25rem;
}
.week-headings, .week-chart { display: grid; grid-template-columns: repeat(7, minmax(0, 1fr)); column-gap: .14rem; }
.week-headings { grid-column: 2; }
.week-day { display: grid; justify-items: center; gap: .1rem; }
.weekday { color: var(--secondary); font-size: .75rem; line-height: 1.1; }
.week-day time { display: grid; place-items: center; min-width: 1.55em; min-height: 1.55em; font-size: .88rem; font-variant-numeric: tabular-nums; }
.week-day .today { border-radius: 50%; background: var(--accent); color: var(--on-accent); font-weight: 600; }
.hour-axis, .week-chart, .day-track { position: relative; }
.hour-axis { min-width: 5ch; font-size: .78rem; font-variant-numeric: tabular-nums; }
.hour-axis span {
  position: absolute; inset-inline-end: 0; transform: translateY(-50%); color: var(--secondary);
  white-space: nowrap; line-height: 1;
}
.hour-axis .covered-tick { visibility: hidden; }
.hour-axis .raise-tick { transform: translateY(-100%); }
.hour-axis .lower-tick { transform: none; }
.week-chart { isolation: isolate; }
.hour-guide { position: absolute; z-index: 1; inset-inline: 0; border-block-start: 1px solid color-mix(in srgb, var(--stroke) 24%, transparent); }
.day-track { min-width: 0; overflow: hidden; background: var(--calendar-track); border-radius: .16rem; }
.busy-slot { position: absolute; z-index: 2; min-height: 1px; border-radius: .14rem; background: var(--subject-stroke); }
.mini-now { z-index: 3; --now-rule-start: calc(.15rem - var(--axis-gap)); }
.now-label {
  position: absolute; inset-inline-end: calc(100% + var(--axis-gap)); top: 0; transform: translateY(-50%);
  font-size: .78rem; font-weight: 650; font-variant-numeric: tabular-nums; white-space: nowrap; line-height: 1;
}
:global(:root[data-low-vision] .calendar-shortcut .busy-slot) { box-shadow: inset 0 0 0 1px var(--calendar-slot-ink); }
@media (max-height: 36rem) {
  .calendar-week { display: none; }
}
@media (forced-colors: active) {
  .week-day .today { outline: 1px solid Highlight; }
  .hour-guide { border-color: GrayText; }
  .day-track { outline: 1px solid GrayText; outline-offset: -1px; }
  .busy-slot { forced-color-adjust: none; background: Highlight; }
}
</style>
