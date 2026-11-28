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

export function fileError(file) {
  if (!file || !file.size) return "Выберите непустой файл с расписанием.";
  if (!/\.(csv|xlsx|pdf)$/i.test(file.name)) return "Выберите таблицу Excel, CSV или текстовый PDF.";
  return file.size > 1024 * 1024 ? "Файл больше 1 МБ. Сохраните отдельно нужную часть расписания." : "";
}

export async function encodeFile(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  for (let offset = 0; offset < bytes.length; offset += 8192)
    binary += String.fromCharCode(...bytes.subarray(offset, offset + 8192));
  return btoa(binary);
}
