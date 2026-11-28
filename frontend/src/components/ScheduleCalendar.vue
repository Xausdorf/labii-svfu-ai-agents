<script setup>
import { computed, nextTick, ref, shallowRef, watch } from "vue";
import { clock, currentMinute, daysFrom, formatDay, shiftDay, weekStart } from "../calendar.js";
import { calendarLayout } from "../calendar-layout.js";
import { groupColors, subjectHue } from "../calendar-colors.js";
import CalendarEventEditor from "./CalendarEventEditor.vue";
import Icon from "./Icon.vue";

const props = defineProps({
  day: { type: String, required: true }, today: { type: String, required: true },
  now: String, lessons: { type: Array, default: () => [] },
  courses: { type: Array, default: () => [] },
  hiddenGroups: { type: Array, default: () => [] }, loading: Boolean, error: String,
  saveLesson: Function, deleteLesson: Function,
});
const emit = defineEmits(["update:day", "update:hiddenGroups", "retry", "close"]);
const viewport = ref(null), nowLine = ref(null), selected = shallowRef(null), editor = shallowRef(null);
const createButton = ref(null);
const days = computed(() => daysFrom(weekStart(props.day), 7));
const visibleLessons = computed(() => props.lessons.filter(lesson => !props.hiddenGroups.includes(lesson.group || "")));
const layout = computed(() => calendarLayout(days.value, props.loading || props.error ? [] : visibleLessons.value));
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
const groups = computed(() => [...new Set([...props.courses.map(course => course.group).filter(group => typeof group === "string"),
  ...props.lessons.map(lesson => lesson.group || "")])].sort((a, b) => a.localeCompare(b, "ru", { numeric: true })));
const groupHues = computed(() => groupColors(groups.value));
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
function toggleGroup(group, visible) {
  const hidden = new Set(props.hiddenGroups);
  if (visible) hidden.delete(group);
  else hidden.add(group);
  emit("update:hiddenGroups", [...hidden]);
}
function createLesson(day, startMinute = 540) {
  if (props.saveLesson) editor.value = { day, startMinute, id: "personal:" + crypto.randomUUID(), revision: 0 };
}
function createInColumn(event, day) {
  const rect = event.currentTarget.getBoundingClientRect();
  const minutes = firstHour.value * 60 + (event.clientY - rect.top) / rect.height * hourCount.value * 60;
  createLesson(day, Math.max(0, Math.min(1425, Math.floor(minutes / 15) * 15)));
}
function openLesson(lesson, day) {
  if (props.saveLesson && lesson.id) {
    editor.value = { day, lesson, id: lesson.id, revision: lesson.revision };
  } else {
    selected.value = selected.value === lesson ? null : lesson;
  }
}
async function save(fields) {
  const { id, revision } = editor.value;
  await props.saveLesson({ ...fields, id, revision });
  if (props.hiddenGroups.includes(fields.group || "")) toggleGroup(fields.group || "", true);
}
function remove() {
  const { id, revision } = editor.value;
  return props.deleteLesson({ id, revision });
}
async function finishEdit(day) {
  editor.value = null;
  if (day && !days.value.includes(day)) emit("update:day", day);
  await nextTick();
  // The original lesson button may have disappeared after a move or deletion.
  const active = document.activeElement;
  const calendar = createButton.value?.closest("dialog");
  if (calendar && (active === calendar || !calendar.contains(active))) {
    createButton.value.focus({ preventScroll: true });
  }
}
watch(() => [props.day, props.lessons, props.hiddenGroups], () => { selected.value = null; });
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
    <aside class="calendar-sidebar" aria-label="Управление расписанием">
      <button v-if="saveLesson" ref="createButton" type="button" class="create-lesson" data-create-lesson @click="createLesson(day)">
        <Icon name="plus" /> Создать занятие
      </button>
      <fieldset v-if="groups.length" class="group-list">
        <legend>Группы</legend>
        <div class="group-options">
          <label v-for="item in groups" :key="item" class="group-option" :style="{ '--group-hue': groupHues.get(item) }">
            <input type="checkbox" :checked="!hiddenGroups.includes(item)" :value="item" @change="toggleGroup(item, $event.target.checked)" />
            <span :title="item || 'Без группы'">{{ item || 'Без группы' }}</span>
          </label>
        </div>
      </fieldset>
    </aside>
    <header class="calendar-heading">
      <h2 id="schedule-calendar-heading" aria-live="polite"><span class="sr-only">Расписание на неделю </span>{{ period }}</h2>
      <div class="date-nav" role="group" aria-label="Перейти к неделе">
        <button type="button" class="icon-button" aria-label="Предыдущая неделя" @click="move(-1)"><span class="chevron previous" /></button>
        <button type="button" @click="emit('update:day', today)">Сегодня</button>
        <button type="button" class="icon-button" aria-label="Следующая неделя" @click="move(1)"><span class="chevron" /></button>
      </div>
      <button type="button" class="icon-button calendar-close" data-close-calendar aria-label="Закрыть календарь" @click="emit('close')"><Icon name="close" /></button>
    </header>
    <div v-if="error" class="calendar-note" role="alert">{{ error }} <button type="button" @click="emit('retry')">Повторить</button></div>
    <p v-else-if="loading" class="calendar-note" role="status">Загружаем расписание…</p>
    <p v-else-if="empty && groups.length && groups.every(item => hiddenGroups.includes(item))" class="calendar-note" role="status">Выберите группу, чтобы увидеть занятия.</p>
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
          :class="{ 'today-track': column.day === today, editable: saveLesson }" role="group" :aria-label="formatDay(column.day, fullDate)"
          @click.self="createInColumn($event, column.day)">
          <button v-for="event in column.events" :key="event.key" type="button" class="lesson" :style="slotStyle(event)"
            :aria-label="description(event.lesson)" :title="description(event.lesson)" :aria-haspopup="saveLesson && event.lesson.id ? 'dialog' : undefined"
            @click="openLesson(event.lesson, column.day)">
            <span class="lesson-text calendar-subject-color" :style="{ '--subject-hue': subjectHue(event.lesson), '--group-hue': groupHues.get(event.lesson.group || '') }">
              <span class="lesson-time">{{ clock(event.from) }}–{{ clock(event.to) }}</span>
              <strong>{{ event.lesson.course }}</strong>
              <span class="lesson-group"><i aria-hidden="true" />{{ event.lesson.group || 'Без группы' }}</span>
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
    <CalendarEventEditor v-if="editor" :lesson="editor.lesson" :day="editor.day" :start-minute="editor.startMinute"
      :courses="courses" :groups="groups" :save="save" :remove="editor.lesson && deleteLesson ? remove : undefined"
      @close="editor = null" @saved="finishEdit" />
  </div>
</template>

<style scoped>
.schedule-calendar {
  --grid-line: color-mix(in srgb, var(--stroke) 25%, transparent);
  --sidebar-fill: color-mix(in srgb, var(--surface) 66%, var(--user-fill));
  --track-surface: var(--surface);
  display: grid; grid-template: "sidebar heading" auto "sidebar note" auto "sidebar week" minmax(0, 1fr)
    / clamp(12rem, 17vw, 14rem) minmax(0, 1fr);
  height: 100%; min-height: 0; min-width: 0; color: var(--ink); background: var(--surface);
}
.calendar-heading {
  grid-area: heading; display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center;
  gap: .4rem clamp(.35rem, 1vw, .9rem); padding: .95rem clamp(.75rem, 1.9vw, 1.45rem);
}
.calendar-heading h2 {
  margin: 0; min-width: 0; font-size: clamp(1.15rem, 2vw, 1.62rem); line-height: 1.18;
  font-weight: 620; letter-spacing: -.025em; text-wrap: balance;
}
button { border: 0; border-radius: .5rem; background: transparent; font: inherit; color: inherit; }
.calendar-heading button { min-height: max(44px, 2.75rem); padding: .35rem .65rem; }
button:hover { background: var(--user-fill); }
.date-nav { display: flex; align-items: center; gap: .05rem; border: 1px solid var(--grid-line); border-radius: .65rem; }
.date-nav button:not(.icon-button) { font-weight: 570; }
.icon-button { display: inline-grid; width: max(44px, 2.75rem); place-items: center; }
.calendar-close { color: var(--secondary); }
.chevron { display: inline-block; width: .55rem; height: .55rem; border: solid currentColor; border-width: 1.6px 1.6px 0 0; transform: rotate(45deg); }
.chevron.previous { transform: rotate(-135deg); }
.calendar-sidebar {
  grid-area: sidebar; display: flex; min-width: 0; flex-direction: column; gap: 1.75rem; padding: 1rem .85rem;
  overflow: auto; border-inline-end: 1px solid var(--grid-line); background: var(--sidebar-fill);
}
.create-lesson { display: inline-flex; align-items: center; justify-content: center; gap: .45rem; min-height: 2.85rem;
  padding: .55rem .65rem; color: var(--on-accent); background: var(--accent); font-weight: 620; line-height: 1.2; }
.create-lesson:hover { background: color-mix(in srgb, var(--accent) 90%, var(--ink)); }
.create-lesson svg { width: 1.1rem; height: 1.1rem; flex: none; }
.group-list { min-width: 0; margin: 0; padding: 0; border: 0; }
.group-list legend { padding-inline: .4rem; margin-bottom: .45rem; font-weight: 630; font-size: .88rem; }
.group-options { display: grid; gap: .12rem; }
.group-option { display: flex; align-items: center; gap: .6rem; min-width: 0; min-height: 2.4rem; padding: .25rem .45rem;
  border-radius: .45rem; cursor: pointer; }
.group-option:hover { background: var(--user-fill); }
.group-option span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.group-option input { flex: none; margin: 0; width: 1.15rem; height: 1.15rem; cursor: pointer;
  accent-color: light-dark(oklch(47% .15 var(--group-hue)), oklch(76% .14 var(--group-hue))); }
.group-option:has(input:not(:checked)) { color: var(--secondary); }
.calendar-note { grid-area: note; margin: 0; padding: .4rem 1.4rem .8rem; color: var(--secondary); overflow-wrap: anywhere; }
.calendar-note button { min-height: 2.75rem; text-decoration: underline; }
.lesson-detail { color: var(--ink); }

.calendar-viewport { grid-area: week; min-width: 0; min-height: 0; overflow: auto; overscroll-behavior: contain; border-top: 1px solid var(--grid-line); }
.calendar-viewport:focus-visible { outline-offset: -2px; }
.calendar-grid {
  --axis: 4rem; --day-head: 3.65rem; --plot-inset: .6rem;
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
.day-heading { display: flex; justify-content: center; align-items: center; gap: .25rem; }
.weekday { font-size: .86rem; line-height: 1.1; }
.weekday::first-letter { text-transform: uppercase; }
.day-number {
  display: grid; place-items: center; min-width: 1.6rem; height: 1.6rem; border-radius: 50%;
  color: var(--ink); font-size: 1.12rem; line-height: 1; font-weight: 570; font-variant-numeric: tabular-nums;
}
.day-heading[aria-current="date"] .day-number { color: var(--on-accent); background: var(--accent); font-weight: 700; }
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
.day-track.editable { cursor: cell; }
.now-track { grid-column: 2 / -1; position: relative; pointer-events: none; z-index: 2; }
.now-track .calendar-now-line { top: var(--now-position); }

.lesson, .lesson:hover { background: transparent; }
.lesson {
  position: absolute; min-width: 0; min-height: 2px; padding: 0; overflow: hidden;
  container-type: size; border-radius: .42rem; text-align: start;
}
.lesson-text {
  position: absolute; inset: 1px 2px; display: flex; flex-direction: column; align-items: flex-start; justify-content: flex-start;
  gap: .15rem; overflow: hidden; padding: .28rem .4rem; border-radius: inherit; border-inline-start: 3px solid var(--subject-stroke);
  background: var(--subject-fill); color: var(--subject-ink); line-height: 1.2;
}
.lesson:hover .lesson-text { box-shadow: inset 0 0 0 1px var(--subject-stroke); }
.lesson:focus-visible { z-index: 1; outline-offset: -2px; }
.lesson-time, .lesson strong, .lesson-group { display: block; max-width: 100%; flex: none; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.lesson-time, .lesson-group { font-size: .8rem; }
.lesson-time { font-variant-numeric: tabular-nums; }
.lesson-group i { display: inline-block; width: .5em; height: .5em; margin-inline-end: .38em; border-radius: 50%;
  vertical-align: .1em; background: light-dark(oklch(47% .15 var(--group-hue)), oklch(76% .14 var(--group-hue))); }
.lesson strong { font-size: .95rem; font-weight: 650; }
@container (max-height: 3.55rem) { .lesson-group { display: none; } }
@container (max-height: 2.45rem) { .lesson-time { display: none; } }
@media (max-width: 54rem) {
  .schedule-calendar { grid-template: "heading" auto "sidebar" auto "note" auto "week" minmax(0, 1fr) / minmax(0, 1fr); }
  .calendar-sidebar { flex-direction: row; align-items: center; gap: .75rem; padding: .4rem .8rem .65rem;
    border: 0; background: var(--surface); overflow: hidden; }
  .create-lesson { flex-shrink: 0; min-height: 2.55rem; }
  .group-list { flex: 1; overflow: hidden; }
  .group-list legend { position: absolute; width: 1px; height: 1px; overflow: hidden; clip-path: inset(50%); }
  .group-options { display: flex; overflow-x: auto; }
  .group-option { flex: none; max-width: 13rem; }
  .calendar-grid { --axis: 3.5rem; --day-head: 3.2rem; }
  .calendar-note { padding: .4rem .85rem; }
}
@media (max-width: 36rem) {
  .calendar-heading { gap: .1rem .5rem; padding: .45rem .8rem .1rem; grid-template-columns: minmax(0, 1fr) auto; }
  .calendar-heading h2 { grid-column: 1; grid-row: 1; }
  .calendar-close { grid-column: 2; grid-row: 1; }
  .date-nav { grid-column: 1 / -1; grid-row: 2; justify-self: start; }
  .calendar-sidebar { padding-top: .55rem; gap: .45rem; }
  .create-lesson, .group-option { font-size: .9rem; }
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
