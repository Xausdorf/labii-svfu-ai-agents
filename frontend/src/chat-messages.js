import { validChanges } from "./calendar-proposal.js";

export const emptyAnswer = "Ассистент вернул пустой ответ. Повторите вопрос.";
export const interruptedAnswer = "Ответ прервался при обновлении страницы.";
export const connectionError = "Нет связи с сервером. Проверьте соединение и повторите запрос.";
const homeworkKey = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/iu;
const validVersion = version => Number.isSafeInteger(version) && version > 0;
// Older clients saved these two gateway responses without the server's error code.
const legacyProviderErrors = new Set([
  "Выбранная модель недоступна. Попробуйте другую модель.",
  "Сбой на стороне конкурсного API. Повторите запрос позже.",
]);

function validMaterialContext(context) {
  if (!context || (context.question !== undefined && typeof context.question !== "string")) return false;
  return (typeof context.question === "string" && typeof context.topic === "string") || (Array.isArray(context.source_ids) && context.source_ids.length > 0
    && context.source_ids.every(id => typeof id === "string" && id.trim()));
}

function validHomeworkOption(option) {
  if (typeof option?.label !== "string" || !option.label.trim()) return false;
  if (option.id !== undefined) return typeof option.id === "string" && homeworkKey.test(option.id) && validVersion(option.version);
  const fields = [option.lesson, option.source, option.group].filter(value => value != null);
  return fields.length > 0 && fields.every(value => typeof value === "string" && value.trim());
}

export function assistantMessage(text, sources, choices, question, day, presentation, calendar = {}) {
  return {
    role: "assistant", text: typeof text === "string" && text.trim() ? text : emptyAnswer,
    question, day,
    sources: Array.isArray(sources) ? sources.filter(s => s && ["document", "section", "text"].every(k => typeof s[k] === "string")) : [],
    choices: Array.isArray(choices) ? choices.filter(c => typeof c === "string" && c.trim()) : [],
    ...(Array.isArray(calendar.scheduleOptions) ? { scheduleOptions: calendar.scheduleOptions.filter(option =>
      option && typeof option.courseId === "string" && typeof option.label === "string" && option.label.trim()
      && (option.lessonId === undefined || typeof option.lessonId === "string")
      && (option.aliases === undefined || (Array.isArray(option.aliases) && option.aliases.every(a => typeof a === "string")))) } : {}),
    ...(validMaterialContext(calendar.materialContext) ? { materialContext: calendar.materialContext } : {}),
    ...(Array.isArray(calendar.materialOptions) ? { materialOptions: calendar.materialOptions.filter(option =>
      option && typeof option.id === "string" && typeof option.label === "string"
      && (option.source === undefined || (typeof option.source === "string" && typeof option.question === "string"
        && Array.isArray(option.formats) && option.formats.every(format => typeof format === "string")))) } : {}),
    ...(typeof presentation === "string" && /^\/api\/presentations\/[a-f0-9]{32}$/u.test(presentation)
      ? { presentation } : {}),
    ...(typeof calendar.presentationId === "string" ? { presentationId: calendar.presentationId } : {}),
    ...(typeof calendar.scheduleLesson?.id === "string" && calendar.scheduleLesson.id.length > 0
      && calendar.scheduleLesson.id.length <= 180 && /^\d{4}-\d{2}-\d{2}$/u.test(calendar.scheduleLesson.day)
      ? { scheduleLesson: { id: calendar.scheduleLesson.id, day: calendar.scheduleLesson.day } } : {}),
    ...(calendar.homeworkReviewUnbound === true ? { homeworkReviewUnbound: true } : {}),
    ...(calendar.homeworkReviewUnbound !== true && typeof calendar.homeworkId === "string" && homeworkKey.test(calendar.homeworkId)
      ? { homeworkId: calendar.homeworkId } : {}),
    ...(calendar.homeworkKind === "announcement" ? { homeworkKind: "announcement" } : {}),
    ...(Array.isArray(calendar.announcementOptions) ? { announcementOptions: calendar.announcementOptions.filter(option =>
      option && ["courseId", "group", "label"].every(key => typeof option[key] === "string")) } : {}),
    ...(validVersion(calendar.homeworkVersion) ? { homeworkVersion: calendar.homeworkVersion } : {}),
    ...(["save", "preview"].includes(calendar.homeworkDeadlinePrompt) ? { homeworkDeadlinePrompt: calendar.homeworkDeadlinePrompt } : {}),
    ...(validVersion(calendar.homeworkPreviewVersion)
      ? { homeworkPreviewVersion: calendar.homeworkPreviewVersion } : {}),
    ...(Array.isArray(calendar.homeworkOptions) ? { homeworkOptions: calendar.homeworkOptions.filter(validHomeworkOption) } : {}),
    ...(calendar.calendarClarification === true ? { calendarClarification: true } : {}),
    ...(validChanges(calendar.calendarChanges) ? { calendarChanges: calendar.calendarChanges } : {}),
    ...(typeof calendar.attachmentId === "string" && calendar.attachmentId.length <= 128 && calendar.attachmentId
      ? { attachmentId: calendar.attachmentId } : {}),
  };
}

export function restoreMessages(saved) {
  if (!Array.isArray(saved)) return [];
  const messages = saved.flatMap(m => {
    if (m?.role === "user" && typeof m.text === "string" && m.text.trim()) return [{ role: "user", text: m.text,
      ...(typeof m.attachmentName === "string" && m.attachmentName.length <= 255 && m.attachmentName ? { attachmentName: m.attachmentName } : {}) }];
    if (m?.role === "assistant") return [assistantMessage(m.text, m.sources, m.choices, m.question, m.day, m.presentation, m)];
    if (m?.role === "service" && typeof m.text === "string") {
      let code = m.code;
      if (code === undefined && !m.stopped && typeof m.request?.question === "string" && legacyProviderErrors.has(m.text)) {
        code = "provider_unavailable";
      }
      return [{ role: "service", text: m.text, request: m.request, ...(m.stopped === true ? { stopped: true } : {}),
        ...(code !== undefined ? { code } : {}) }];
    }
    return [];
  });
  const last = saved.at(-1);
  if (last?.role === "user" && typeof last.pending?.question === "string") {
    messages.push({ role: "service", text: interruptedAnswer, request: last.pending });
  }
  return messages;
}
