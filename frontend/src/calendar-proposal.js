import { courseNameKey } from "./course-options.js";

const yakutsk = { timeZone: "Asia/Yakutsk" };
const dateLabel = new Intl.DateTimeFormat("ru-RU", { ...yakutsk, day: "numeric", month: "long", year: "numeric" });
const timeLabel = new Intl.DateTimeFormat("ru-RU", { ...yakutsk, hour: "2-digit", minute: "2-digit" });

export function lessonTime(lesson) {
  const start = new Date(lesson.start), end = new Date(lesson.end);
  const first = dateLabel.format(start), last = dateLabel.format(end);
  const until = first === last ? timeLabel.format(end) : last + ", " + timeLabel.format(end);
  return first + ", " + timeLabel.format(start) + "–" + until;
}

export function validChanges(changes) {
  const isLesson = lesson => lesson && typeof lesson.course === "string" && lesson.course.trim()
    && Date.parse(lesson.end) > Date.parse(lesson.start);
  return Array.isArray(changes) && changes.length > 0 && changes.length <= 100 && changes.every(change => {
    const lesson = change?.lesson;
    return ["create", "update", "delete"].includes(change?.action)
      && isLesson(lesson) && (!change.before || isLesson(change.before))
      && (change.action === "create" || (typeof lesson.id === "string" && Number.isInteger(lesson.revision)));
  });
}

function lessonGroup(lesson) {
  return typeof lesson.group === "string" ? lesson.group.trim() : "";
}

function importMappingKey(lesson) {
  return JSON.stringify([courseNameKey(lesson.course), courseNameKey(lessonGroup(lesson))]);
}

export function importCourseMappings(changes, options, choices) {
  const mappings = new Map();
  const ids = new Set(options.map(course => course.id));
  for (const { action, lesson } of changes) {
    if (action !== "create" || lesson.courseId || lesson.course_id) continue;
    const name = lesson.course.trim(), group = lessonGroup(lesson), key = importMappingKey(lesson);
    if (mappings.has(key)) continue;
    const nameKey = courseNameKey(name), groupKey = courseNameKey(group);
    const matches = options.filter(course => courseNameKey(course.name) === nameKey);
    const groupMatches = group ? matches.filter(course => course.groups.some(item => courseNameKey(item) === groupKey)) : matches;
    const canCreate = !matches.length;
    const defaultCourse = groupMatches.length === 1 ? groupMatches[0]
      : matches.length === 1 && !matches[0].groups.length ? matches[0] : null;
    const choice = choices.get(key);
    let value = canCreate ? null : defaultCourse?.id || "";
    if (choice !== undefined) value = ids.has(choice) || (choice === null && canCreate) ? choice : "";
    mappings.set(key, { key, name, group, value, canCreate, options });
  }
  return [...mappings.values()];
}

export function mapImportedCourses(changes, mappings) {
  if (mappings.some(mapping => mapping.value === "")) return null;
  const byLesson = new Map(mappings.map(mapping => [mapping.key, mapping]));
  return changes.map(change => {
    if (change.action !== "create" || change.lesson.courseId) return change;
    if (change.lesson.course_id) return { ...change, lesson: { ...change.lesson, courseId: change.lesson.course_id } };
    const mapping = byLesson.get(importMappingKey(change.lesson));
    if (!mapping?.value) return change;
    const course = mapping.options.find(option => option.id === mapping.value);
    return { ...change, lesson: { ...change.lesson, course: course.name, courseId: course.id } };
  });
}

export const attachmentTypes = ".xls,.xlsx,.csv,.tsv,.pdf,.docx,.txt,.md,.png,.jpg,.jpeg,.webp";

export function fileError(file) {
  if (!file || !file.size) return "Выберите непустой файл.";
  if (!attachmentTypes.split(",").includes(file.name.match(/\.[^.]+$/u)?.[0].toLowerCase()))
    return "Поддерживаются Excel, CSV, TSV, PDF, Word (.docx), текст, PNG, JPEG и WebP.";
  return file.size > 1024 * 1024 ? "Файл больше 1 МБ. Приложите нужные страницы или уменьшите изображение." : "";
}

// Phone photos frequently exceed the upload limit. Resize them locally before transmission.
export async function preparePhoto(file) {
  if (!/\.(?:png|jpe?g|webp)$/iu.test(file.name) || file.size <= 1024 * 1024
      || file.size > 24 * 1024 * 1024 || typeof createImageBitmap !== "function") return file;
  const image = await createImageBitmap(file);
  try {
    const scale = Math.min(1, 2600 / Math.max(image.width, image.height));
    const canvas = document.createElement("canvas");
    canvas.width = Math.max(1, Math.round(image.width * scale));
    canvas.height = Math.max(1, Math.round(image.height * scale));
    const ctx = canvas.getContext("2d", { alpha: false });
    ctx.fillStyle = "white";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
    for (const quality of [.9, .75, .6]) {
      const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/jpeg", quality));
      if (blob?.size && blob.size <= 1024 * 1024)
        return new File([blob], file.name.replace(/\.[^.]+$/u, ".jpg"), { type: blob.type });
    }
    return file;
  } finally { image.close(); }
}

export async function encodeFile(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 8192)
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  return btoa(binary);
}
