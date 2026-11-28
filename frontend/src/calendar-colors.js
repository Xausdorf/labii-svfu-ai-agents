// Shared by event edges, the miniature and the group checkboxes.
const calendarHues = [240, 30, 215, 335, 155, 272, 78, 183, 308];

function colorHash(name) {
  let hash = 2166136261;
  for (const char of String(name).trim().replace(/\s+/gu, " ").toLocaleLowerCase("ru").normalize("NFC")) {
    hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
  }
  return hash >>> 0;
}

export function subjectHue(lesson) {
  return calendarHues[colorHash(lesson.course || lesson.course_id || "") % calendarHues.length];
}

export function groupColors(groups) {
  const colors = new Map();
  const used = new Set();
  const slots = Math.max(calendarHues.length, groups.length);
  for (const group of groups) {
    let slot = colorHash(group) % slots;
    while (used.has(slot)) slot = (slot + 1) % slots;
    used.add(slot);
    const hue = calendarHues[slot % calendarHues.length];
    colors.set(group, (hue + Math.floor(slot / calendarHues.length) * 7) % 360);
  }
  return colors;
}
