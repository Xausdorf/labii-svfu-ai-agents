function colorHash(name) {
  let hash = 2166136261;
  for (const char of String(name).trim().replace(/\s+/gu, " ").toLocaleLowerCase("ru").normalize("NFC")) {
    hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
  }
  return hash >>> 0;
}

export function subjectHue(lesson) {
  return colorHash(lesson.course || lesson.course_id || "") % 360;
}

export function groupColors(groups) {
  const colors = new Map();
  const used = new Set();
  const slots = Math.max(12, groups.length);
  for (const group of groups) {
    let slot = colorHash(group) % slots;
    while (used.has(slot)) slot = (slot + 1) % slots;
    used.add(slot);
    colors.set(group, Math.round((220 + slot * 360 / slots) % 360));
  }
  return colors;
}
