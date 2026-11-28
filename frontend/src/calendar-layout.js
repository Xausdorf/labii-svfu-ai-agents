const minute = 60_000;
const dayLength = 24 * 60 * minute;

// Give each connected group of overlapping lessons its own columns.
function placeOverlaps(events) {
  events.sort((a, b) => a.from - b.from || b.to - a.to);
  let group = [], laneEnds = [];
  function finishGroup() {
    for (const event of group) event.lanes = laneEnds.length;
    group = [];
    laneEnds = [];
  }
  for (const event of events) {
    if (group.length && laneEnds.every(end => end <= event.from)) finishGroup();
    const free = laneEnds.findIndex(end => end <= event.from);
    event.lane = free < 0 ? laneEnds.length : free;
    laneEnds[event.lane] = event.to;
    group.push(event);
  }
  finishGroup();
  return events;
}

export function calendarLayout(days, lessons) {
  const intervals = lessons.map((lesson, index) => ({
    lesson, key: lesson.id ?? index, start: Date.parse(lesson.start), end: Date.parse(lesson.end),
  })).filter(({ start, end }) => end > start);
  let firstHour = 9, lastHour = 21;
  const columns = days.map(day => {
    const midnight = Date.parse(day + "T00:00:00+09:00");
    const events = [];
    for (const { lesson, key, start, end } of intervals) {
      const from = (Math.max(start, midnight) - midnight) / minute;
      const to = (Math.min(end, midnight + dayLength) - midnight) / minute;
      if (from >= to) continue;
      events.push({ lesson, key, from, to });
      firstHour = Math.min(firstHour, Math.floor(from / 60));
      lastHour = Math.max(lastHour, Math.ceil(to / 60));
    }
    return { day, events: placeOverlaps(events) };
  });
  return { firstHour, lastHour, columns };
}
