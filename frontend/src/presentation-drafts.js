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

export function writePresentation(storage, owner, deck) {
  const saved = { ...deck, updatedAt: new Date().toISOString() };
  storage.setItem(presentationPrefix(owner) + saved.id, JSON.stringify(saved));
  return saved;
}
