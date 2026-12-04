export function courseNameKey(name) {
  return name.trim().replace(/\s+/gu, " ").toLocaleLowerCase("ru");
}

export function isLegacyCalendarCourse(id) {
  return id.startsWith("personal:") || id.startsWith("retired:");
}

function origin(id) {
  if (id.startsWith("subject:")) return "Мой курс";
  if (id.startsWith("retired:")) return "Из прежнего каталога";
  if (id.startsWith("personal:")) return "Курс из календаря";
  return "Общее расписание";
}

export function courseOptions(courses, subjects = []) {
  const byId = new Map(), nameCounts = new Map();
  for (const { id, name, group } of courses) {
    if (!id || !name) continue;
    if (!byId.has(id)) byId.set(id, { id, name, groups: new Set() });
    if (group) byId.get(id).groups.add(group);
  }
  for (const { id, name } of subjects) {
    if (!id || !name) continue;
    const courseId = "subject:" + id;
    byId.set(courseId, { id: courseId, name, groups: byId.get(courseId)?.groups || new Set() });
  }
  for (const { name } of byId.values()) {
    const key = courseNameKey(name);
    nameCounts.set(key, (nameCounts.get(key) || 0) + 1);
  }
  const rows = [...byId.values()].map(({ id, name, groups }) => {
    const groupNames = [...groups].sort((a, b) => a.localeCompare(b, "ru", { numeric: true }));
    const label = nameCounts.get(courseNameKey(name)) > 1 || id.startsWith("retired:")
      ? [name, groupNames.join(", "), origin(id)].filter(Boolean).join(" · ") : name;
    return { id, name, label, groups: groupNames };
  });
  const labelCounts = new Map();
  for (const { label } of rows) {
    const key = courseNameKey(label);
    labelCounts.set(key, (labelCounts.get(key) || 0) + 1);
  }
  for (const row of rows) {
    if (labelCounts.get(courseNameKey(row.label)) > 1) row.label += " · " + row.id.replace(/^subject:/, "");
  }
  return rows.sort((a, b) => a.label.localeCompare(b.label, "ru", { numeric: true }));
}

export function ownedCourseOptions(courses, subjects) {
  const ids = new Set(subjects.map(subject => "subject:" + subject.id));
  return courseOptions(courses.filter(course => ids.has(course.id)), subjects);
}
