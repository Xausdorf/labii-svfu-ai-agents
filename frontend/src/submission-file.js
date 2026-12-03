export const submissionLimit = 16000;

export async function readSubmissionFile(file) {
  if (!/\.sql$/iu.test(file.name) || file.name.length > 180 || file.size > 64000) {
    throw new Error("Выберите файл .sql размером до 64 КБ с именем до 180 символов.");
  }
  try {
    const text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
    if (!text.trim() || text.includes("\0") || text.length > submissionLimit) throw new Error();
    return { text, filename: file.name };
  } catch {
    throw new Error("Укажите непустой текст в UTF-8 длиной до 16 000 символов.");
  }
}
