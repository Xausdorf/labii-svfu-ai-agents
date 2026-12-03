import { ref } from "vue";
import { routeModel } from "./chat-models.js";

const pendingKey = (owner, chatId) => "teaching-assistant.presentation-turn:" + owner + ":" + chatId;

function readTurn(owner, chat) {
  try {
    const body = JSON.parse(sessionStorage.getItem(pendingKey(owner, chat.id)));
    if (body?.chatId === chat.id && body.expectedRevision === chat.revision && typeof body.question === "string" && body.requestId) return body;
    sessionStorage.removeItem(pendingKey(owner, chat.id));
  } catch { /* Retry still works within this page. */ }
}

function storeTurn(owner, chatId, body) {
  try {
    if (body) sessionStorage.setItem(pendingKey(owner, chatId), JSON.stringify(body));
    else sessionStorage.removeItem(pendingKey(owner, chatId));
  } catch { /* Storage is optional. */ }
}

export function usePresentationChats(history, post, directory = () => null) {
  const decks = ref([]);
  const turns = ref(new Map());
  const chatById = id => history.chats.value.find(item => item.id === id);
  const currentOwner = () => history.profile.value?.id;

  function load(snapshot) {
    decks.value = snapshot.presentations || [];
    turns.value = new Map();
    for (const chat of history.chats.value.filter(item => item.type === "presentation")) {
      const body = readTurn(snapshot.profile.id, chat);
      if (body) turns.value.set(chat.id, { body: routeModel(body, directory(), chat.modelId), error: "Ответ прервался. Можно продолжить с того же запроса." });
    }
  }

  function accept(result) {
    if (result.chat) history.receivePresentation(result.chat);
    const deck = result.presentation;
    if (!deck) return;
    const previous = decks.value.find(item => item.id === deck.id);
    if (!previous || previous.revision <= deck.revision) {
      decks.value = [deck, ...decks.value.filter(item => item.id !== deck.id)];
    }
  }

  async function create(fields) {
    const owner = currentOwner();
    const result = await post("/api/presentation-chats/create", fields, owner);
    if (!owner || currentOwner() !== owner) throw new Error("Профиль изменился. Откройте презентации заново.");
    accept(result);
    return chatById(result.chat.id);
  }

  async function turn(chat, question, retry = false) {
    const owner = currentOwner();
    if (!owner || chat.busy || chatById(chat.id) !== chat) return;
    const previous = turns.value.get(chat.id)?.body;
    const body = routeModel(retry && previous ? previous : {
      chatId: chat.id, question, requestId: crypto.randomUUID(), expectedRevision: chat.revision,
    }, directory(), chat.modelId);
    if (!body.question?.trim()) return;
    const live = () => owner === currentOwner() && chatById(chat.id) === chat;
    turns.value.set(chat.id, { body, error: "" });
    storeTurn(owner, chat.id, body);
    chat.busy = true;
    try {
      const result = await post("/api/presentation-chats/turn", body, owner);
      if (!live()) return;
      accept(result);
      turns.value.delete(chat.id);
      storeTurn(owner, chat.id, null);
    } catch (error) {
      if (!live()) return;
      if (error.data?.chat?.id === chat.id) {
        accept(error.data);
        // A changed chat needs a fresh review of its latest revision before resubmission.
        if (!chat.draft.trim()) chat.draft = body.question;
        storeTurn(owner, chat.id, null);
        turns.value.set(chat.id, { error: error.message });
      } else {
        turns.value.set(chat.id, { body, error: error.message });
      }
    } finally { if (live()) chat.busy = false; }
  }

  async function update(action, fields) {
    const owner = currentOwner();
    if (!owner) throw new Error("Профиль недоступен.");
    try {
      const result = await post("/api/presentation-chats/" + action, fields, owner);
      if (currentOwner() === owner && chatById(fields.chatId)) accept(result);
    } catch (error) {
      if (currentOwner() === owner && error.data?.chat?.id === fields.chatId && chatById(fields.chatId)) accept(error.data);
      throw error;
    }
  }

  async function remove(chatId) {
    const owner = currentOwner();
    if (chatById(chatId)?.busy) throw new Error("Дождитесь ответа перед удалением презентации.");
    await history.remove(chatId);
    if (currentOwner() !== owner) return;
    decks.value = decks.value.filter(deck => deck.chatId !== chatId);
    turns.value.delete(chatId);
    storeTurn(owner, chatId, null);
  }

  return { decks, turns, load, create, turn, update, remove };
}
