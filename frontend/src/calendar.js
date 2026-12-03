const asUtcDate = day => new Date(day + "T00:00:00Z");
const dayLength = 86_400_000;

// A calendar day is a civil date in the timetable, independent of the browser's time zone.
export function shiftDay(day, offset) {
  const date = asUtcDate(day);
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

export function weekStart(day) {
  return shiftDay(day, -((asUtcDate(day).getUTCDay() + 6) % 7));
}

export function daysFrom(start, count) {
  return Array.from({ length: count }, (_, index) => shiftDay(start, index));
}

export function rangeLength(start, end) {
  return Math.round((asUtcDate(end) - asUtcDate(start)) / dayLength) + 1;
}

export function isWeekend(day) {
  const weekday = asUtcDate(day).getUTCDay();
  return weekday === 0 || weekday === 6;
}

export function formatDay(day, options) {
  return asUtcDate(day).toLocaleDateString("ru-RU", { ...options, timeZone: "UTC" });
}

export function currentMinute(today, now) {
  if (!/T.*(?:Z|[+-]\d\d:\d\d)$/i.test(now)) return null;
  const elapsed = Date.parse(now) - Date.parse(today + "T00:00:00+09:00");
  return elapsed >= 0 && elapsed < dayLength ? Math.floor(elapsed / 60_000) : null;
}

export function clock(minutes) {
  return [Math.floor(minutes / 60), Math.floor(minutes % 60)].map(part => String(part).padStart(2, "0")).join(":");
}
