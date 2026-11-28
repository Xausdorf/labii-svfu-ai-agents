<script setup>
import { computed, nextTick, ref, shallowRef, watch } from "vue";
import { clock, currentMinute, daysFrom, formatDay, shiftDay, weekStart } from "../calendar.js";
import { calendarLayout } from "../calendar-layout.js";
import Icon from "./Icon.vue";

const props = defineProps({
  day: { type: String, required: true }, today: { type: String, required: true },
  now: String, lessons: { type: Array, default: () => [] },
  courses: { type: Array, default: () => [] }, courseId: { type: String, default: "" },
  group: { type: String, default: "" }, loading: Boolean, error: String,
});
const emit = defineEmits(["update:day", "update:courseId", "update:group", "retry", "close"]);
const filtersOpen = ref(false), viewport = ref(null), nowLine = ref(null), selected = shallowRef(null);
const days = computed(() => daysFrom(weekStart(props.day), 7));
const layout = computed(() => calendarLayout(days.value, props.loading || props.error ? [] : props.lessons));
const todayIndex = computed(() => days.value.indexOf(props.today));
const marker = computed(() => todayIndex.value >= 0 ? currentMinute(props.today, props.now) : null);
const firstHour = computed(() => marker.value === null ? layout.value.firstHour
  : Math.min(layout.value.firstHour, Math.max(0, Math.ceil(marker.value / 60) - 1)));
const lastHour = computed(() => marker.value === null ? layout.value.lastHour
  : Math.max(layout.value.lastHour, Math.min(24, Math.floor(marker.value / 60) + 1)));
const hourCount = computed(() => lastHour.value - firstHour.value);
const hourLabels = computed(() => Array.from({ length: hourCount.value + 1 }, (_, i) => i + firstHour.value)
  .filter(hour => marker.value === null || Math.abs(hour * 60 - marker.value) > 24));
const position = minutes => (minutes / 60 - firstHour.value) / hourCount.value * 100 + "%";
const empty = computed(() => layout.value.columns.every(column => !column.events.length));
const courseOptions = computed(() => [...new Map(props.courses.map(course => [course.id, course.name]))]);
const groups = computed(() => [...new Set(props.courses.filter(course => !props.courseId || course.id === props.courseId)
  .map(course => course.group).filter(Boolean))].sort((a, b) => a.localeCompare(b, "ru")));
const fullDate = { day: "numeric", month: "long", year: "numeric" };
const period = computed(() => {
  const first = days.value[0], last = days.value.at(-1);
  if (first.slice(0, 7) === last.slice(0, 7)) return formatDay(first, { day: "numeric" }) + "–" + formatDay(last, fullDate);
  const startFormat = first.slice(0, 4) === last.slice(0, 4) ? { day: "numeric", month: "long" } : fullDate;
  return formatDay(first, startFormat) + " — " + formatDay(last, fullDate);
});
const localDate = new Intl.DateTimeFormat("ru-RU", { ...fullDate, timeZone: "Asia/Yakutsk" });
const localTime = new Intl.DateTimeFormat("ru-RU", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Yakutsk" });

function description(lesson) {
  const start = new Date(lesson.start), end = new Date(lesson.end);
  const fromDay = localDate.format(start), endDay = localDate.format(end);
  const when = fromDay + ", " + localTime.format(start) + "–" + (fromDay === endDay ? "" : endDay + ", ") + localTime.format(end);
  return [when, lesson.course, lesson.kind, lesson.group, lesson.topic, lesson.room && "ауд. " + lesson.room].filter(Boolean).join(" · ");
}
function slotStyle(event) {
  return {
    top: position(event.from), height: (event.to - event.from) / (hourCount.value * 60) * 100 + "%",
    insetInlineStart: event.lane / event.lanes * 100 + "%", width: 100 / event.lanes + "%",
  };
}
function move(direction) {
  emit("update:day", shiftDay(props.day, direction * 7));
}
function chooseCourse(id) {
  if (id && props.group && !props.courses.some(course => course.id === id && course.group === props.group)) emit("update:group", "");
  emit("update:courseId", id);
}
watch(() => [props.day, props.lessons, props.courseId, props.group], () => { selected.value = null; });
watch([() => props.day, () => marker.value !== null], async () => {
  await nextTick();
  const pane = viewport.value;
  if (!pane) return;
  if (pane.scrollWidth > pane.clientWidth) {
    const column = pane.querySelector('[data-day="' + props.day + '"]');
    const axis = pane.querySelector(".zone");
    if (column && axis) pane.scrollLeft = column.offsetLeft - axis.offsetWidth;
  }
  if (nowLine.value && pane.scrollHeight > pane.clientHeight) {
    const offset = nowLine.value.getBoundingClientRect().top - pane.getBoundingClientRect().top;
    if (offset < pane.querySelector(".zone").offsetHeight || offset > pane.clientHeight - 12)
      pane.scrollTop += offset - pane.clientHeight / 2;
  }
}, { immediate: true });
</script>

<template>
  <div class="schedule-calendar">
    <header class="calendar-heading">
      <h2 id="schedule-calendar-heading" aria-live="polite"><span class="sr-only">Расписание на неделю </span>{{ period }}</h2>
      <div class="date-nav" role="group" aria-label="Перейти к неделе">
        <button type="button" class="icon-button" aria-label="Предыдущая неделя" @click="move(-1)"><span class="chevron previous" /></button>
        <button type="button" @click="emit('update:day', today)">Сегодня</button>
        <button type="button" class="icon-button" aria-label="Следующая неделя" @click="move(1)"><span class="chevron" /></button>
      </div>
      <button type="button" class="filter-toggle" :class="{ active: courseId || group }" :aria-expanded="filtersOpen" aria-controls="calendar-filters" @click="filtersOpen = !filtersOpen">
        Фильтры <span class="chevron" />
      </button>
      <button type="button" class="icon-button calendar-close" data-close-calendar aria-label="Закрыть календарь" @click="emit('close')"><Icon name="close" /></button>
    </header>
    <div v-show="filtersOpen" id="calendar-filters" class="filters">
      <label>Курс<select :value="courseId" @change="chooseCourse($event.target.value)">
        <option value="">Все курсы</option><option v-for="[id, name] in courseOptions" :key="id" :value="id">{{ name }}</option>
      </select></label>
      <label>Группа<select :value="group" @change="emit('update:group', $event.target.value)">
        <option value="">Все группы</option><option v-for="item in groups" :key="item">{{ item }}</option>
      </select></label>
    </div>
    <div v-if="error" class="calendar-note" role="alert">{{ error }} <button type="button" @click="emit('retry')">Повторить</button></div>
    <p v-else-if="loading" class="calendar-note" role="status">Загружаем расписание…</p>
    <p v-else-if="empty" class="calendar-note" role="status">Занятий нет.</p>
    <p v-else-if="selected" id="calendar-lesson" class="calendar-note lesson-detail" role="status">{{ description(selected) }}</p>
    <div ref="viewport" class="calendar-viewport" tabindex="0" role="region" :aria-label="'Расписание, ' + period" :aria-busy="loading">
      <div class="calendar-grid" :style="{ '--hours': hourCount, '--now-position': marker === null ? undefined : position(marker) }">
        <div class="zone" aria-label="Время Якутска">Якутск</div>
        <time v-for="(date, index) in days" :key="date" class="day-heading" :data-day="date" :datetime="date"
          :style="{ gridColumn: index + 2 }" :aria-current="date === today ? 'date' : undefined"
          :aria-label="(date === today ? 'Сегодня, ' : '') + formatDay(date, { weekday: 'long', ...fullDate })">
          <span class="weekday">{{ formatDay(date, { weekday: 'short' }) }}</span>
          <span class="day-number">{{ formatDay(date, { day: 'numeric' }) }}</span>
        </time>
        <div class="hours" aria-hidden="true">
          <span v-for="hour in hourLabels" :key="hour" :style="{ top: position(hour * 60) }">{{ clock(hour * 60) }}</span>
          <span v-if="marker !== null" class="now-time">{{ clock(marker) }}</span>
        </div>
        <div v-for="(column, index) in layout.columns" :key="column.day" class="day-track" :style="{ gridColumn: index + 2 }"
          :class="{ 'today-track': column.day === today }" role="group" :aria-label="formatDay(column.day, fullDate)">
          <button v-for="event in column.events" :key="event.key" type="button" class="lesson" :style="slotStyle(event)"
            :aria-label="description(event.lesson)" :aria-expanded="selected === event.lesson" :aria-controls="selected === event.lesson ? 'calendar-lesson' : undefined"
            @click="selected = selected === event.lesson ? null : event.lesson">
            <span class="lesson-text">
              <span class="lesson-time">{{ clock(event.from) }}–{{ clock(event.to) }}</span>
              <strong>{{ event.lesson.course }}</strong><span class="lesson-group">{{ event.lesson.group }}</span>
            </span>
          </button>
        </div>
        <div v-if="marker !== null" class="now-track">
          <div ref="nowLine" class="calendar-now-line" data-calendar-now role="img" :aria-label="'Сейчас ' + clock(marker) + ' по Якутску'">
            <span class="calendar-today-line" data-calendar-today-line :data-day="today" :style="{ gridColumn: todayIndex + 1 }"></span>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.schedule-calendar {
  --grid-line: color-mix(in srgb, var(--stroke) 24%, transparent);
  --track-surface: color-mix(in srgb, var(--surface) 80%, var(--calendar-track));
  display: flex; flex-direction: column; height: 100%; min-height: 0; min-width: 0; overflow: auto;
  padding: clamp(.9rem, 2.4vw, 1.85rem); color: var(--ink); background: var(--surface);
}
.calendar-heading {
  display: grid; grid-template-columns: minmax(0, 1fr) auto auto auto; align-items: center;
  gap: .4rem clamp(.5rem, 1.35vw, 1.25rem); margin-bottom: 1rem;
}
.calendar-heading h2 {
  margin: 0; min-width: 0; font-size: clamp(1.45rem, 2.5vw, 2rem); line-height: 1.12;
  font-weight: 620; letter-spacing: -.025em; text-wrap: balance;
}
button { border: 0; border-radius: .5rem; background: transparent; font: inherit; color: inherit; }
.calendar-heading button { min-height: max(44px, 2.75rem); padding: .35rem .65rem; }
button:hover, .filter-toggle[aria-expanded="true"] { background: var(--user-fill); }
.date-nav { display: flex; align-items: center; gap: .05rem; }
.date-nav button:not(.icon-button) { font-weight: 570; }
.icon-button { display: inline-grid; width: max(44px, 2.75rem); place-items: center; }
.calendar-close { color: var(--secondary); }
.chevron { display: inline-block; width: .55rem; height: .55rem; border: solid currentColor; border-width: 1.6px 1.6px 0 0; transform: rotate(45deg); }
.chevron.previous { transform: rotate(-135deg); }
.filter-toggle { color: var(--secondary); }
.filter-toggle.active { font-weight: 640; color: var(--ink); }
.filter-toggle .chevron { width: .42rem; height: .42rem; margin: 0 .15rem .15rem .35rem; transform: rotate(135deg); }
.filter-toggle[aria-expanded="true"] .chevron { transform: rotate(-45deg); }

.filters { display: flex; flex-wrap: wrap; gap: .55rem 1rem; margin-bottom: 1rem; }
.filters label { display: grid; gap: .25rem; min-width: 0; max-width: 100%; color: var(--secondary); font-size: .91rem; }
.filters select { max-width: 100%; min-height: 2.75rem; padding: .25rem .55rem; font: inherit; color: var(--ink); background: var(--surface); border: 1px solid var(--stroke); border-radius: .42rem; }
.calendar-note { margin: 0 0 .7rem; color: var(--secondary); overflow-wrap: anywhere; }
.calendar-note button { min-height: 2.75rem; text-decoration: underline; }
.lesson-detail { color: var(--ink); }

.calendar-viewport { flex: 1; min-height: min(9rem, 40vh); overflow: auto; overscroll-behavior: contain; border-top: 1px solid var(--grid-line); }
.calendar-viewport:focus-visible { outline-offset: -2px; }
.calendar-grid {
  --axis: 4.25rem; --day-head: 4.35rem; --plot-inset: .8rem;
  display: grid; position: relative; isolation: isolate; height: 100%;
  min-block-size: calc(var(--day-head) + 2 * var(--plot-inset) + var(--hours) * 3.25rem);
  min-inline-size: calc(var(--axis) + 7 * 6.4rem);
  grid-template-columns: var(--axis) repeat(7, minmax(0, 1fr)); grid-template-rows: var(--day-head) minmax(0, 1fr);
}
.zone, .day-heading {
  position: sticky; inset-block-start: 0; z-index: 4; grid-row: 1; background: var(--surface);
  border-bottom: 1px solid var(--grid-line); color: var(--secondary);
}
.zone { grid-column: 1; inset-inline-start: 0; z-index: 5; align-content: center; padding-inline-end: .55rem; text-align: end; font-size: .8rem; }
.day-heading { display: flex; flex-direction: column; justify-content: center; align-items: flex-start; gap: .12rem; padding-inline-start: .65rem; }
.weekday { padding-inline-start: .34rem; font-size: .81rem; line-height: 1.1; }
.weekday::first-letter { text-transform: uppercase; }
.day-number {
  display: grid; place-items: center; min-width: 1.6rem; height: 1.6rem; border-radius: 50%;
  color: var(--ink); font-size: 1.12rem; line-height: 1; font-weight: 570; font-variant-numeric: tabular-nums;
}
.day-heading[aria-current="date"] .day-number { color: var(--calendar-slot-ink); background: var(--calendar-slot); font-weight: 700; }
.day-heading[aria-current="date"] .weekday { color: var(--ink); font-weight: 630; }

.hours, .day-track, .now-track { grid-row: 2; margin-block: var(--plot-inset); }
.hours { position: sticky; grid-column: 1; inset-inline-start: 0; z-index: 3; background: var(--surface); }
.hours span {
  position: absolute; inset-inline-end: .55rem; transform: translateY(-50%); color: var(--secondary);
  font-size: .8rem; font-variant-numeric: tabular-nums; line-height: 1.15;
}
.hours .now-time { top: var(--now-position); color: var(--calendar-now); font-weight: 700; }
.day-track {
  position: relative; min-width: 0; border-inline-start: 1px solid var(--grid-line); border-bottom: 1px solid var(--grid-line);
  background-color: var(--track-surface);
  background-image: linear-gradient(to bottom, var(--grid-line) 1px, transparent 1px);
  background-size: 100% calc(100% / var(--hours));
}
.today-track { background-color: color-mix(in srgb, var(--calendar-slot) 5%, var(--track-surface)); }
.now-track { grid-column: 2 / -1; position: relative; pointer-events: none; z-index: 2; }
.now-track .calendar-now-line { top: var(--now-position); }

.lesson, .lesson:hover { background: transparent; }
.lesson {
  position: absolute; min-width: 0; min-height: 2px; padding: 0; overflow: hidden;
  container-type: size; border-radius: .42rem; text-align: start; color: var(--calendar-slot-ink);
}
.lesson-text {
  position: absolute; inset: 1px 2px; display: flex; flex-direction: column; align-items: flex-start; justify-content: center;
  gap: .12rem; overflow: hidden; padding: .22rem .46rem; border-radius: inherit; background: var(--calendar-slot); line-height: 1.2;
}
.lesson:hover .lesson-text, .lesson[aria-expanded="true"] .lesson-text { box-shadow: inset 0 0 0 2px var(--calendar-slot-ink); }
.lesson:focus-visible { z-index: 1; outline-offset: -2px; }
.lesson-time, .lesson strong, .lesson-group { display: block; max-width: 100%; flex: none; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.lesson-time, .lesson-group { font-size: .8rem; }
.lesson-time { font-variant-numeric: tabular-nums; }
.lesson strong { font-size: .95rem; font-weight: 650; }
@container (max-height: 3.55rem) { .lesson-group { display: none; } }
@container (max-height: 2.45rem) { .lesson-time { display: none; } }
@media (max-width: 48rem) {
  .calendar-heading { grid-template-columns: minmax(0, 1fr) auto auto; gap: .2rem .4rem; margin-bottom: .65rem; }
  .calendar-heading h2 { grid-column: 1 / 3; grid-row: 1; }
  .calendar-close { grid-column: 3; grid-row: 1; }
  .date-nav { grid-column: 1; grid-row: 2; justify-self: start; }
  .filter-toggle { grid-column: 2 / 4; grid-row: 2; justify-self: end; }
  .calendar-grid { --axis: 3.5rem; --day-head: 3.65rem; }
}
:global(:root[data-low-vision] .schedule-calendar) { --grid-line: var(--stroke); }
:global(:root[data-low-vision] .schedule-calendar .lesson) { min-width: 0; min-height: 2px; }
:global(:root[data-low-vision] .schedule-calendar .lesson-text) { border: 1px solid var(--ink); }
@media (forced-colors: active) {
  .day-track { border-color: GrayText; background-image: linear-gradient(to bottom, GrayText 1px, transparent 1px); }
  .lesson-text { border: 1px solid ButtonText; }
  .day-heading[aria-current="date"] .day-number { outline: 2px solid Highlight; }
}
</style>
