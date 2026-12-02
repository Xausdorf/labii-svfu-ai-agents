const themes = ["cobalt", "vermilion", "meadow"];

export function presentationPrefix(owner) {
  return "teaching-assistant.presentations.v1:" + encodeURIComponent(owner) + ":";
}

export function generatedPresentation({ title, slides }, count) {
  return {
    id: crypto.randomUUID(),
    title,
    theme: themes[count % themes.length],
    slides: slides.map(slide => ({ id: crypto.randomUUID(), title: slide.title, body: slide.body })),
  };
}

export function presentationsForSubject(decks, subjectId) {
  return subjectId ? decks.filter(deck => deck.subjectId === subjectId) : decks;
}

export function editedPresentation(deck, slides) {
  const retained = slides.filter(slide => slide.title.trim() || slide.body.trim()).map(slide => ({ ...slide }));
  if (!retained.length) throw new Error("Добавьте заголовок или текст хотя бы на один слайд.");
  return { ...deck, title: retained[0].title.trim() || "Презентация", slides: retained };
}

export async function downloadPresentation(deck, signal) {
  const response = await fetch("/api/presentations/export", {
    method: "POST", headers: { "Content-Type": "application/json" }, signal,
    body: JSON.stringify({ theme: themes.includes(deck.theme) ? deck.theme : themes[0],
      slides: deck.slides.map(({ title, body }) => ({ title, body })) }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    throw new Error(error.error || "Не удалось скачать файл. Попробуйте ещё раз.");
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = (deck.title.replace(/[<>:"/\\|?*\u0000-\u001F]+/g, " ").trim().slice(0, 96) || "Презентация") + ".pptx";
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export function readPresentations(storage, owner) {
  const prefix = presentationPrefix(owner), decks = [];
  for (let i = 0; i < storage.length; i++) {
    const key = storage.key(i);
    if (!key?.startsWith(prefix)) continue;
    let deck;
    try { deck = JSON.parse(storage.getItem(key)); } catch { continue; }
    if (deck?.id !== key.slice(prefix.length) || typeof deck.title !== "string" || !Array.isArray(deck.slides)) continue;
    if (!deck.slides.length || !deck.slides.every(s => typeof s?.id === "string" && typeof s.title === "string" && typeof s.body === "string")) continue;
    decks.push(deck);
  }
  return decks.sort((a, b) => String(b.updatedAt || "").localeCompare(String(a.updatedAt || "")) || a.title.localeCompare(b.title, "ru"));
}

function withDeckLock(owner, id, operation) {
  const key = presentationPrefix(owner) + id;
  const run = async () => operation(key);
  return globalThis.navigator?.locks ? navigator.locks.request(key, run) : run();
}

export class PresentationConflict extends Error {}

function checkVersion(raw, expected) {
  if (raw == null && expected) throw new PresentationConflict("Презентацию уже удалили в другой вкладке.");
  if (raw != null && (!expected || JSON.stringify(JSON.parse(raw)) !== JSON.stringify(expected))) {
    throw new PresentationConflict("Презентация изменилась в другой вкладке. Откройте её заново.");
  }
}

export async function writePresentation(storage, owner, deck, expected = null) {
  return withDeckLock(owner, deck.id, key => {
    checkVersion(storage.getItem(key), expected);
    const saved = { ...deck, updatedAt: new Date().toISOString() };
    storage.setItem(key, JSON.stringify(saved));
    return saved;
  });
}

export async function deletePresentation(storage, owner, expected) {
  return withDeckLock(owner, expected.id, key => {
    const raw = storage.getItem(key);
    if (raw == null) return;
    checkVersion(raw, expected);
    storage.removeItem(key);
  });
}
