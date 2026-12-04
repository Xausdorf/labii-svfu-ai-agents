<script setup>
import { computed, nextTick, ref, shallowRef, watch } from "vue";
import { clock, currentMinute, daysFrom, formatDay, isWeekend, rangeLength, shiftDay, weekStart } from "../calendar.js";
import { calendarLayout } from "../calendar-layout.js";
import { groupColors, subjectHue } from "../calendar-colors.js";
import CalendarEventEditor from "./CalendarEventEditor.vue";
import CalendarFilters from "./CalendarFilters.vue";
import CalendarProposalDialog from "./CalendarProposalDialog.vue";
import Icon from "./Icon.vue";

const props = defineProps({
  day: { type: String, required: true }, today: { type: String, required: true },
  now: String, lessons: { type: Array, default: () => [] },
  courses: { type: Array, default: () => [] },
  courseId: { type: String, default: "" }, range: Object,
  subjects: { type: Array, default: () => [] },
  hiddenGroups: { type: Array, default: () => [] }, loading: Boolean, error: String,
  saveLesson: Function, deleteLesson: Function,
  profile: Object, modelId: String, request: Function, applyCalendar: Function,
});
const emit = defineEmits(["update:day", "update:courseId", "update:range", "update:hiddenGroups", "retry", "close"]);
const viewport = ref(null), nowLine = ref(null), selected = shallowRef(null), editor = shallowRef(null);
const createButton = ref(null);
const groupsOpen = ref(false);
const controls = ref(null), filterButton = ref(null);
const importing = ref(false), importResult = ref("");
const available = computed(() => !props.error && !props.loading);
const start = computed(() => props.range?.start || weekStart(props.day));
const end = computed(() => props.range?.end || shiftDay(start.value, 6));
const count = computed(() => rangeLength(start.value, end.value));
const days = computed(() => count.value <= 7 ? daysFrom(start.value, count.value) : []);
const visibleLessons = computed(() => props.lessons.filter(lesson => !props.hiddenGroups.includes(lesson.group || "")
  && (!props.courseId || lesson.course_id === props.courseId)));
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
const agenda = computed(() => {
  const byDay = new Map();
  for (const lesson of visibleLessons.value) {
    // The calendar API returns lessons in chronological order with Yakutsk timestamps.
    const date = lesson.start.slice(0, 10) < start.value ? start.value : lesson.start.slice(0, 10);
    if (!byDay.has(date)) byDay.set(date, []);
    byDay.get(date).push(lesson);
  }
  return byDay;
});
const empty = computed(() => days.value.length ? layout.value.columns.every(column => !column.events.length) : !agenda.value.size);
function groupNames(courseId) {
  const catalog = props.courses.filter(course => !courseId || course.id === courseId);
  const lessons = props.lessons.filter(lesson => !courseId || lesson.course_id === courseId);
  return [...new Set([...catalog.map(course => course.group).filter(Boolean),
    ...lessons.map(lesson => lesson.group || "")])].sort((a, b) => a.localeCompare(b, "ru", { numeric: true }));
}
const groups = computed(() => groupNames(props.courseId));
const groupHues = computed(() => groupColors(groupNames("")));
const visibleGroupCount = computed(() => groups.value.filter(group => !props.hiddenGroups.includes(group)).length);
const filtered = computed(() => visibleGroupCount.value < groups.value.length);
const fullDate = { day: "numeric", month: "long", year: "numeric" };
const period = computed(() => {
  const first = start.value, last = end.value;
  if (first === last) return formatDay(first, fullDate);
  if (first.slice(0, 7) === last.slice(0, 7)) return formatDay(first, { day: "numeric" }) + "–" + formatDay(last, fullDate);
  const startFormat = first.slice(0, 4) === last.slice(0, 4) ? { day: "numeric", month: "long" } : fullDate;
  return formatDay(first, startFormat) + " — " + formatDay(last, fullDate);
});
const localDate = new Intl.DateTimeFormat("ru-RU", { ...fullDate, timeZone: "Asia/Yakutsk" });
const localTime = new Intl.DateTimeFormat("ru-RU", { hour: "2-digit", minute: "2-digit", timeZone: "Asia/Yakutsk" });

function agendaTime(lesson, date) {
  const startDay = lesson.start.slice(0, 10), endDay = lesson.end.slice(0, 10);
  const shortDate = { day: "numeric", month: "short" };
  const from = (startDay !== date ? formatDay(startDay, shortDate) + " " : "") + localTime.format(new Date(lesson.start));
  const to = (endDay !== startDay ? formatDay(endDay, shortDate) + " " : "") + localTime.format(new Date(lesson.end));
  return from + "–" + to;
}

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
function canMove(direction) {
  const edge = shiftDay(direction < 0 ? start.value : end.value, direction * count.value);
  return /^\d{4}-\d{2}-\d{2}$/.test(edge) && edge >= "0001-01-01";
}
function move(direction) {
  groupsOpen.value = false;
  if (props.range) {
    const from = shiftDay(start.value, direction * count.value);
    setPeriod({ start: from, end: shiftDay(end.value, direction * count.value) }, from);
  } else emit("update:day", shiftDay(props.day, direction * 7));
}
function setPeriod(range, day) {
  emit("update:range", range);
  emit("update:day", day);
}
function resetFilters() {
  emit("update:courseId", "");
  emit("update:hiddenGroups", []);
  setPeriod(null, props.today);
}
function outsideControls(event) {
  if (groupsOpen.value && !controls.value?.contains(event.target)) groupsOpen.value = false;
}
function closeGroups(event) {
  if (!groupsOpen.value || !filterButton.value?.offsetWidth) return;
  event.preventDefault();
  event.stopPropagation();
  groupsOpen.value = false;
  filterButton.value.focus();
}
function imported(result) {
  importing.value = false;
  importResult.value = `Сохранено изменений: ${result.applied}.` + (result.skipped ? ` Уже учтено: ${result.skipped}.` : "");
}
function toggleGroup(group, visible) {
  const hidden = new Set(props.hiddenGroups);
  if (visible) hidden.delete(group);
  else hidden.add(group);
  emit("update:hiddenGroups", [...hidden]);
}
function createLesson(day, startMinute = 540) {
  if (available.value && props.saveLesson) editor.value = { day, startMinute, id: "personal:" + crypto.randomUUID(), revision: 0 };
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
  if (day && (day < start.value || day > end.value)) setPeriod(null, day);
  await nextTick();
  // The original lesson button may have disappeared after a move or deletion.
  const active = document.activeElement;
  const calendar = createButton.value?.closest("dialog");
  if (calendar && (active === calendar || !calendar.contains(active))) {
    createButton.value.focus({ preventScroll: true });
  }
}
watch(() => [props.day, props.range, props.courseId, props.lessons, props.hiddenGroups], () => { selected.value = null; });
async function scrollToDay() {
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
}
function goToToday() {
  if (props.range) setPeriod({ start: props.today, end: props.today }, props.today);
  else if (props.day === props.today) scrollToDay();
  else emit("update:day", props.today);
}
watch([() => props.day, () => marker.value !== null], scrollToDay, { immediate: true });
</script>

<template>
  <div class="schedule-calendar" @keydown.esc="closeGroups" @pointerdown="outsideControls" @focusin="outsideControls">
    <header class="calendar-heading">
      <h2 id="schedule-calendar-heading" aria-live="polite"><span class="sr-only">Расписание </span>{{ period }}</h2>
      <div class="date-nav" role="group" aria-label="Перейти по расписанию">
        <button type="button" class="today-button" @click="goToToday">Сегодня</button>
        <button type="button" class="icon-button" :disabled="!canMove(-1)" :aria-label="range ? 'Предыдущий период' : 'Предыдущая неделя'" @click="move(-1)"><span class="chevron previous" /></button>
        <button type="button" class="icon-button" :disabled="!canMove(1)" :aria-label="range ? 'Следующий период' : 'Следующая неделя'" @click="move(1)"><span class="chevron" /></button>
      </div>
      <button type="button" class="icon-button calendar-close" data-close-calendar aria-label="Закрыть календарь" @click="emit('close')"><Icon name="close" /></button>
    </header>
    <aside ref="controls" class="calendar-sidebar" aria-label="Управление расписанием">
      <button v-if="saveLesson" ref="createButton" type="button" class="create-lesson" data-create-lesson :disabled="!available" @click="createLesson(day)">
        <Icon name="plus" /> Создать занятие
      </button>
      <button v-if="profile && !profile.guest && request && applyCalendar" type="button" class="import-lesson" aria-haspopup="dialog" aria-label="Импорт расписания" title="Импорт расписания"
        @click="groupsOpen = false; importResult = ''; importing = true"><Icon name="file" /><span>Импорт расписания</span></button>
      <button ref="filterButton" type="button" class="group-toggle" aria-controls="schedule-filters" :aria-expanded="groupsOpen" @click="groupsOpen = !groupsOpen">
        Фильтры<span v-if="filtered" class="group-count">{{ visibleGroupCount }}/{{ groups.length }}</span>
        <span v-else-if="courseId || range" class="filter-indicator"><span class="sr-only">включены</span></span>
        <span class="chevron" aria-hidden="true" />
      </button>
      <div id="schedule-filters" class="calendar-filters" :class="{ 'is-open': groupsOpen }">
        <CalendarFilters :courses="courses" :course-id="courseId" :range="range" :day="day" :today="today"
          @course="emit('update:courseId', $event)" @period="setPeriod" />
        <fieldset v-if="groups.length" class="group-list">
        <legend>Группы</legend>
        <div class="group-options">
          <label v-for="item in groups" :key="item" class="group-option calendar-group-color" :style="{ '--group-hue': groupHues.get(item) }">
            <input type="checkbox" :checked="!hiddenGroups.includes(item)" :value="item" @change="toggleGroup(item, $event.target.checked)" />
            <span :title="item || 'Без группы'">{{ item || 'Без группы' }}</span>
          </label>
        </div>
        <button v-if="filtered" class="reset-groups" type="button" @click="emit('update:hiddenGroups', [])">Показать все группы</button>
        </fieldset>
        <button v-if="courseId || range" class="reset-groups" type="button" @click="resetFilters">Сбросить фильтры</button>
        <button type="button" class="finish-groups" @click="groupsOpen = false; filterButton.focus()">Готово</button>
      </div>
    </aside>
    <div v-if="error" class="calendar-note" role="alert">{{ error }} <button type="button" @click="emit('retry')">Повторить</button></div>
    <p v-else-if="loading" class="calendar-note" role="status">Загружаем расписание…</p>
    <p v-else-if="empty && filtered" class="calendar-note" role="status">
      {{ visibleGroupCount ? "Нет занятий для выбранных групп." : "Выберите группу, чтобы увидеть занятия." }}
      <button type="button" @click="emit('update:hiddenGroups', [])">Показать все</button>
    </p>
    <p v-else-if="empty" class="calendar-note" role="status">{{ courseId ? 'По этому курсу за выбранный период занятий нет.' : 'Занятий нет.' }}</p>
    <p v-else-if="selected" id="calendar-lesson" class="calendar-note lesson-detail" role="status">{{ description(selected) }}</p>
    <p v-else-if="importResult" class="calendar-note" role="status">{{ importResult }}</p>
    <div class="week-frame">
    <div ref="viewport" class="calendar-viewport" tabindex="0" role="region" :aria-label="'Расписание, ' + period" :aria-busy="loading">
      <div v-if="days.length" class="calendar-grid" :style="{ '--day-count': days.length, '--hours': hourCount, '--now-position': marker === null ? undefined : position(marker) }">
        <div class="zone" aria-label="Время Якутска">Якутск</div>
        <time v-for="(date, index) in days" :key="date" class="day-heading" :data-day="date" :datetime="date"
          :style="{ gridColumn: index + 2 }" :class="{ weekend: isWeekend(date) }" :aria-current="date === today ? 'date' : undefined"
          :aria-label="(date === today ? 'Сегодня, ' : '') + formatDay(date, { weekday: 'long', ...fullDate })">
          <span class="weekday">{{ formatDay(date, { weekday: 'short' }) }}</span>
          <span class="day-number">{{ formatDay(date, { day: 'numeric' }) }}</span>
        </time>
        <div class="hours" aria-hidden="true">
          <span v-for="hour in hourLabels" :key="hour" :style="{ top: position(hour * 60) }">{{ clock(hour * 60) }}</span>
          <span v-if="marker !== null" class="now-time">{{ clock(marker) }}</span>
        </div>
        <div v-for="(column, index) in layout.columns" :key="column.day" class="day-track" :style="{ gridColumn: index + 2 }"
          :class="{ 'today-track': column.day === today, weekend: isWeekend(column.day), editable: available && saveLesson }" role="group" :aria-label="formatDay(column.day, fullDate)"
          @click.self="createInColumn($event, column.day)">
          <button v-for="event in column.events" :key="event.key" type="button" class="lesson" :style="slotStyle(event)"
            :aria-label="description(event.lesson)" :title="description(event.lesson)" :aria-haspopup="saveLesson && event.lesson.id ? 'dialog' : undefined"
            @click="openLesson(event.lesson, column.day)">
            <span class="lesson-text calendar-subject-color" :style="{ '--subject-hue': subjectHue(event.lesson) }">
              <span class="compact-lesson calendar-group-color" :style="{ '--group-hue': groupHues.get(event.lesson.group || '') }" aria-hidden="true"><i></i><Icon name="more" /></span>
              <strong>{{ event.lesson.course }}</strong>
              <span class="lesson-time">{{ clock(event.from) }}–{{ clock(event.to) }}</span>
              <span class="lesson-group calendar-group-color" :style="{ '--group-hue': groupHues.get(event.lesson.group || '') }"><i></i>{{ event.lesson.group || 'Без группы' }}<template v-if="event.lesson.room"> · ауд. {{ event.lesson.room }}</template></span>
            </span>
          </button>
        </div>
        <div v-if="marker !== null" class="now-track">
          <div ref="nowLine" class="calendar-now-line" data-calendar-now role="img" :aria-label="'Сейчас ' + clock(marker) + ' по Якутску'">
            <span class="calendar-today-line" data-calendar-today-line :data-day="today" :style="{ gridColumn: todayIndex + 1 }"></span>
          </div>
        </div>
      </div>
      <div v-else-if="available && !empty" class="calendar-agenda">
        <p class="agenda-zone">Время Якутска</p>
        <section v-for="[date, entries] in agenda" :key="date">
          <h3><time :datetime="date">{{ formatDay(date, { weekday: 'long', month: 'long', day: 'numeric' }) }}</time></h3>
          <button v-for="lesson in entries" :key="lesson.id" type="button" class="agenda-lesson" :aria-label="description(lesson)"
            @click="openLesson(lesson, date)">
            <time>{{ agendaTime(lesson, date) }}</time>
            <span><strong>{{ lesson.course }}</strong><small>{{ [lesson.topic, lesson.kind, lesson.group, lesson.room && 'ауд. ' + lesson.room].filter(Boolean).join(' · ') }}</small></span>
          </button>
        </section>
      </div>
    </div>
    </div>
    <CalendarProposalDialog v-if="importing" :profile="profile" :model-id="modelId" :request="request" :apply="applyCalendar"
      :courses="courses" :subjects="subjects"
      @close="importing = false" @applied="imported" />
    <CalendarEventEditor v-if="editor" :lesson="editor.lesson" :day="editor.day" :start-minute="editor.startMinute" :course-id="courseId"
      :courses="courses" :subjects="subjects" :groups="groups" :save="save" :remove="editor.lesson && deleteLesson ? remove : undefined"
      @close="editor = null" @saved="finishEdit" />
  </div>
</template>

<style scoped>
.schedule-calendar {
  --hour-rule: var(--glass-divider);
  --day-rule: color-mix(in srgb, var(--hour-rule) 76%, transparent);
  --weekend: color-mix(in srgb, var(--ink) 3%, var(--calendar-paper));
  display: grid; grid-template: "heading heading" auto "sidebar note" auto "sidebar week" minmax(0, 1fr)
    / clamp(11.5rem, 16vw, 13.25rem) minmax(0, 1fr);
  height: 100%; min-width: 0; min-height: 0; color: var(--ink);
}
button { border: 1px solid transparent; border-radius: var(--control-radius); background: transparent; color: inherit; font: inherit; }
button:hover { background: var(--control-hover); }
.calendar-heading {
  grid-area: heading; display: grid; grid-template-columns: minmax(0, 1fr) auto auto; align-items: center;
  gap: .4rem .85rem; padding: .8rem clamp(.9rem, 2.5vw, 1.9rem);
  border-bottom: 1px solid var(--glass-divider);
}
.calendar-heading h2 {
  margin: 0; min-width: 0; font-size: clamp(1.3rem, 2.15vw, 1.72rem); font-weight: 590;
  line-height: 1.18; letter-spacing: -.027em; text-wrap: balance;
}
.date-nav { display: flex; align-items: center; }
.date-nav .today-button, .group-toggle {
  min-height: 2.6rem; padding: .3rem .95rem; border-color: var(--control-border);
  background: var(--control-surface); border-radius: 2rem; box-shadow: var(--control-light);
  font-size: .94rem; font-weight: 550;
}
.date-nav .today-button { margin-inline-end: .45rem; }
.date-nav .today-button:hover, .group-toggle:hover { background: var(--control-hover); }
.icon-button { display: inline-grid; place-items: center; width: 2.65rem; min-height: 2.65rem; padding: 0; }
.icon-button:disabled { color: var(--disabled-ink); cursor: default; }
.calendar-close { color: var(--secondary); }
.chevron { display: inline-block; width: .54rem; height: .54rem; border: solid currentColor; border-width: 1.6px 1.6px 0 0; transform: rotate(45deg); }
.chevron.previous { transform: rotate(-135deg); }

.calendar-sidebar {
  grid-area: sidebar; min-width: 0; padding: 1.1rem .9rem; overflow: auto;
  border-inline-end: 1px solid var(--glass-divider); background: var(--control-surface);
}
.create-lesson {
  display: inline-flex; align-items: center; justify-content: center; gap: .45rem; width: 100%; min-height: 2.75rem;
  padding: .5rem .65rem; border-radius: 2rem; background: var(--primary-fill); color: var(--on-accent);
  box-shadow: var(--primary-shadow); font-size: 1rem; font-weight: 570; line-height: 1.15;
}
.create-lesson:hover:enabled { background: var(--button-hover); }
.create-lesson:disabled { color: var(--disabled-ink); cursor: default; background: var(--disabled-fill); box-shadow: none; }
.import-lesson { display: flex; align-items: center; justify-content: center; gap: .45rem; width: 100%; min-height: 2.75rem; margin-block-start: .25rem; font-size: .92rem; }
.import-lesson .icon { width: 1rem; height: 1rem; }
.create-lesson svg { flex: none; width: 1.1rem; height: 1.1rem; }
.group-toggle { display: none; }
.group-count { font-variant-numeric: tabular-nums; }
.filter-indicator { border-radius: 50%; width: .42rem; height: .42rem; background: var(--accent); }
.reset-groups, .finish-groups { min-height: 2.7rem; padding: .3rem .4rem; font-size: .9rem; text-decoration: underline; text-underline-offset: .16em; }
.finish-groups { display: none; }
.group-list { min-width: 0; margin: 0; padding: 0; border: 0; }
.calendar-filters { margin-block-start: 1.1rem; }
.calendar-filters .group-list { margin-block-start: 1.15rem; }
.group-list legend { padding: 0 .4rem; margin-bottom: .5rem; color: var(--secondary); font-size: .875rem; font-weight: 610; }
.group-options { display: grid; gap: .1rem; }
.group-option {
  display: flex; align-items: center; gap: .65rem; min-width: 0; min-height: 2.45rem;
  padding: .3rem .4rem; border-radius: var(--control-radius); cursor: pointer; font-size: 1rem; line-height: 1.25;
}
.group-option:hover { background: var(--control-hover); }
.group-option span { overflow-wrap: anywhere; }
.group-option input { flex: none; margin: 0; width: 1.12rem; height: 1.12rem; cursor: pointer; accent-color: var(--group-check); }
.group-option:has(input:not(:checked)) { color: var(--secondary); }

.calendar-note { grid-area: note; margin: 0; padding: .55rem 1.2rem; border-bottom: 1px solid var(--glass-divider);
  background: var(--calendar-paper); color: var(--secondary); overflow-wrap: anywhere; }
.calendar-note button { min-height: 2.45rem; text-decoration: underline; }
.lesson-detail { color: var(--ink); }
.week-frame { grid-area: week; min-width: 0; min-height: 0; display: grid; padding: 0 .5rem .75rem 0; background: var(--calendar-paper); }
.calendar-viewport { min-width: 0; min-height: 0; overflow: auto; overscroll-behavior: contain;
  scrollbar-width: thin; scrollbar-color: color-mix(in srgb, var(--secondary) 72%, var(--calendar-paper)) var(--calendar-paper); }
.calendar-viewport:focus-visible { outline-offset: -2px; }
.calendar-grid {
  --axis: 4.25rem; --day-head: 3.55rem; --plot-inset: .7rem;
  display: grid; position: relative; isolation: isolate; height: 100%;
  min-block-size: calc(var(--day-head) + 2 * var(--plot-inset) + var(--hours) * 3.45rem);
  min-inline-size: calc(var(--axis) + var(--day-count) * 6.6rem);
  grid-template-columns: var(--axis) repeat(var(--day-count), minmax(0, 1fr)); grid-template-rows: var(--day-head) minmax(0, 1fr);
}
.zone, .day-heading {
  position: sticky; inset-block-start: 0; z-index: 4; grid-row: 1; background: var(--calendar-paper);
  border-bottom: 1px solid var(--hour-rule); color: var(--secondary);
}
.zone { grid-column: 1; inset-inline-start: 0; z-index: 5; align-content: center; padding-inline-end: .5rem; text-align: end; font-size: .875rem; }
.day-heading { display: flex; justify-content: center; align-items: center; gap: .28rem; }
.weekday { font-size: .94rem; }
.weekday::first-letter { text-transform: uppercase; }
.day-number {
  display: grid; place-items: center; min-width: 1.7rem; height: 1.7rem; border-radius: 50%;
  color: var(--ink); font-size: 1.1rem; font-weight: 605; line-height: 1; font-variant-numeric: tabular-nums;
}
.day-heading[aria-current="date"] .day-number { color: var(--on-accent); background: var(--accent); }
.day-heading[aria-current="date"] .weekday { color: var(--ink); font-weight: 625; }

.hours, .day-track, .now-track { grid-row: 2; margin-block: var(--plot-inset); }
.hours { position: sticky; grid-column: 1; inset-inline-start: 0; z-index: 3; background: var(--calendar-paper); }
.hours span {
  position: absolute; inset-inline-end: .5rem; transform: translateY(-50%); color: var(--secondary);
  font-size: .875rem; font-variant-numeric: tabular-nums; line-height: 1.15;
}
.hours .now-time { top: var(--now-position); color: var(--calendar-now); font-weight: 660; }
.day-track {
  position: relative; min-width: 0; border-inline-start: 1px solid var(--day-rule); border-bottom: 1px solid var(--hour-rule);
  background-image: linear-gradient(to bottom, var(--hour-rule) 1px, transparent 1px);
  background-size: 100% calc(100% / var(--hours));
}
.weekend { background-color: var(--weekend); }
.today-track { background-color: color-mix(in srgb, var(--accent) 3%, var(--calendar-paper)); }
.day-track.editable { cursor: cell; }
.now-track { grid-column: 2 / -1; position: relative; pointer-events: none; z-index: 1; }
.now-track .calendar-now-line { top: var(--now-position); grid-template-columns: repeat(var(--day-count), minmax(0, 1fr)); }
.calendar-agenda { padding: .3rem clamp(.9rem, 3vw, 2rem) 1.25rem; }
.agenda-zone { padding-top: .75rem; color: var(--secondary); font-size: .9rem; }
.calendar-agenda section { padding-block-start: 1rem; }
.calendar-agenda h3 { margin: 0 0 .35rem; padding-block-end: .4rem; border-bottom: 1px solid var(--hour-rule); font-size: 1rem; }
.calendar-agenda h3::first-letter { text-transform: uppercase; }
.agenda-lesson { display: grid; width: 100%; grid-template-columns: auto minmax(0, 1fr); align-items: baseline;
  gap: 1rem; padding: .55rem .35rem; text-align: start; }
.agenda-lesson time { color: var(--secondary); font-variant-numeric: tabular-nums; }
.agenda-lesson :is(strong, small) { display: block; overflow-wrap: anywhere; }
.agenda-lesson small { margin-block-start: .2rem; color: var(--secondary); font-size: .9rem; }

.lesson, .lesson:hover { background: transparent; }
.lesson {
  position: absolute; z-index: 2; min-width: 0; min-height: 2px; padding: 0; overflow: hidden;
  container-type: size; border: 0; border-radius: .55rem; text-align: start;
}
.lesson-text {
  position: absolute; inset: 1px 3px; display: flex; flex-direction: column; align-items: flex-start;
  gap: .14rem; padding: .3rem .38rem; overflow: hidden; border-radius: inherit; border: 1px solid var(--subject-stroke);
  background: var(--subject-fill); color: var(--subject-ink); line-height: 1.16;
  box-shadow: var(--control-light);
}
.lesson:hover .lesson-text { box-shadow: inset 0 0 0 1px var(--subject-stroke); }
.lesson:focus-visible { z-index: 3; outline-offset: -2px; }
.lesson-time, .lesson strong, .lesson-group { display: block; max-width: 100%; flex: none; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.lesson strong { font-size: 1rem; font-weight: 630; }
.lesson-time, .lesson-group { font-size: .86rem; }
.lesson-time { font-variant-numeric: tabular-nums; }
.lesson-group { color: color-mix(in srgb, var(--subject-ink) 83%, var(--subject-fill)); }
.lesson-group i, .compact-lesson i {
  display: inline-block; vertical-align: .03em; inline-size: .58em; block-size: .58em; margin-inline-end: .3em;
  border: 1px solid currentColor; border-radius: 50%; background: var(--group-check);
}
.compact-lesson { display: none; }
@container (min-height: 4.6rem) {
  .lesson strong { display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; white-space: normal; overflow-wrap: anywhere; }
}
@container (max-height: 3.75rem) { .lesson-group { display: none; } }
@container (max-height: 2.6rem) { .lesson-time { display: none; } }
@container (max-height: 1.75rem) or (max-width: 4rem) {
  .lesson-text { padding: 0; align-items: center; justify-content: center; }
  .lesson-text > :is(strong, .lesson-time, .lesson-group) { display: none; }
  .compact-lesson { display: flex; align-items: center; justify-content: center; max-height: 100%; }
  .compact-lesson .icon { width: .92rem; height: .92rem; max-height: 100%; }
  .compact-lesson i { width: .4rem; height: .4rem; margin-inline-end: .12rem; }
}

@media (max-width: 54rem) {
  .schedule-calendar { grid-template: "heading" auto "sidebar" auto "note" auto "week" minmax(0, 1fr) / minmax(0, 1fr); }
  .calendar-sidebar {
    position: relative; z-index: 6; display: flex; align-items: center; flex-wrap: wrap; gap: .3rem;
    padding: .4rem .75rem; overflow: visible; border: 0; border-bottom: 1px solid var(--glass-divider); background: transparent;
  }
  .create-lesson { width: auto; padding-inline: .65rem; }
  .import-lesson { margin: 0; width: 2.75rem; }
  .import-lesson span { display: none; }
  .group-toggle { margin-inline-start: auto; display: inline-flex; align-items: center; justify-content: center; gap: .35rem; padding-inline: .6rem; }
  .group-toggle .chevron { width: .45rem; height: .45rem; transform: translateY(-.1rem) rotate(135deg); }
  .group-toggle[aria-expanded="true"] .chevron { transform: translateY(.1rem) rotate(-45deg); }
  .calendar-filters { position: absolute; inset: 100% .75rem auto auto; z-index: 1; display: none; width: min(19rem, calc(100% - 1.5rem));
    box-sizing: border-box; margin: 0; max-height: min(33rem, 58dvh); padding: .85rem; overflow: auto; overscroll-behavior: contain;
    background: var(--surface); border: 1px solid var(--control-border); border-radius: var(--control-radius); box-shadow: var(--glass-shadow); }
  .calendar-filters.is-open, .finish-groups { display: block; }
  .finish-groups { margin-inline-start: auto; }
  .group-options { padding: .12rem; }
  .group-option { min-height: 2.7rem; }
  .calendar-grid { --axis: 3.9rem; }
}
@media (max-width: 42rem) { .week-frame { padding: 0; } }
@media (max-height: 26rem) and (max-width: 54rem) {
  .calendar-heading { padding-block: .2rem; }
  .calendar-sidebar { padding-block: .16rem; }
  .calendar-grid { --day-head: 2.35rem; --plot-inset: .4rem; }
  .calendar-filters { max-height: calc(100dvh - 9rem); }
}
@media (max-width: 36rem) {
  .calendar-heading { grid-template-columns: minmax(0, 1fr) auto; gap: .25rem .55rem; padding: .55rem .9rem .4rem; }
  .calendar-heading h2 { grid-row: 1; grid-column: 1; }
  .calendar-close { grid-row: 1; grid-column: 2; }
  .date-nav { grid-row: 2; grid-column: 1 / -1; justify-self: start; }
  .icon-button { width: 2.75rem; min-height: 2.75rem; }
  .date-nav .today-button, .group-toggle { min-height: 2.75rem; }
  .calendar-grid { --axis: 3.65rem; --day-head: 3rem; min-inline-size: calc(var(--axis) + var(--day-count) * 7rem); }
}
:global(:root[data-low-vision] .schedule-calendar) { --hour-rule: var(--stroke); --day-rule: var(--stroke); }
:global(:root[data-low-vision] .schedule-calendar .lesson) { min-height: 2px; min-width: 0; }
:global(:root[data-low-vision] .schedule-calendar .lesson-text) { border: 1px solid var(--ink); }
:global(:root[data-low-vision] .schedule-calendar .lesson-group) { color: var(--ink); }
@media (forced-colors: active) {
  .calendar-viewport { scrollbar-width: auto; scrollbar-color: auto; }
  .day-track { border-color: GrayText; background-image: linear-gradient(to bottom, GrayText 1px, transparent 1px); }
  .lesson-text, .create-lesson, .today-button, .group-toggle { border: 1px solid ButtonText; }
  .day-heading[aria-current="date"] .day-number { outline: 2px solid Highlight; }
}
</style>
