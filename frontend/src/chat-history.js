import { computed, ref, watch } from "vue";
import { restoreMessages } from "./chat-messages.js";

const activeKey = "teaching-assistant.active-chat.v2";
const legacyKeys = ["teaching-assistant.chat.v1", "kafedra.chat.v1"];
const importKey = "teaching-assistant.legacy-import.v2";
const journalKey = owner => "teaching-assistant.unsaved.v2." + owner;
const draftsKey = owner => "teaching-assistant.named-drafts.v1." + owner;

function read(key) {
  try { return JSON.parse(sessionStorage.getItem(key)); }
  catch { return null; }
}

function write(key, value) {
  try {
    if (value === null) sessionStorage.removeItem(key);
    else sessionStorage.setItem(key, JSON.stringify(value));
  } catch { /* The server remains the primary store. */ }
}

function chatTitle(text) {
  const title = text.trim().replace(/\s+/gu, " ");
  return title.length > 60 ? title.slice(0, 59).trimEnd() + "…" : title;
}

function checkedName(value, maximum) {
  const name = typeof value === "string" ? value.trim() : "";
  if (!name || [...name].length > maximum) throw new Error("Введите название длиной до " + maximum + " символов.");
  return name;
}

function nameConflict(code) {
  return Object.assign(new Error("Название изменилось. Проверьте текущее название и подтвердите переименование ещё раз."), { code });
}

function sameMessages(left, right) {
  // SQLite's JSON serialization sorts keys. Property order is irrelevant to a transcript.
  const ordered = (_, value) => value && typeof value === "object" && !Array.isArray(value)
    ? Object.fromEntries(Object.keys(value).sort().map(key => [key, value[key]])) : value;
  return JSON.stringify(left, ordered) === JSON.stringify(right, ordered);
}

function sameStoredVersion(chat, remote) {
  return remote.updatedAt === chat.storedUpdatedAt && sameMessages(chat.storedMessages, remote.messages);
}

function canAdoptTitle(chat, remote) {
  if (!remote || remote.title === chat.title || remote.revision <= chat.revision) return false;
  if (sameStoredVersion(chat, remote)) return true;
  // The server may already have this write if its acknowledgement was lost before the rename.
  return remote.modelId === chat.modelId && (remote.subjectId ?? null) === chat.subjectId
    && sameMessages(remote.messages, snapshot(chat).messages);
}

function snapshot(chat) {
  // The display restores interrupted requests. Moving a chat must preserve the original stored transcript.
  return { id: chat.id, title: chat.title, messages: chat.moveOnly ? chat.storedMessages : chat.messages, modelId: chat.modelId,
    revision: chat.revision, subjectId: chat.subjectId };
}

export function useChatHistory(request, defaultModel = () => null) {
  const profile = ref(null);
  const chats = ref([]);
  const subjects = ref([]);
  const activeId = ref("");
  const error = ref("");
  const saving = new Map();
  const removing = new Map();
  const renaming = new Map();
  const active = computed(() => chats.value.find(chat => chat.id === activeId.value));
  const recent = computed(() => chats.value.filter(chat => chat.title || chat.messages.length || chat.draft.trim() || chat.draftFile)
    .map(chat => ({ id: chat.id, title: chat.title || chatTitle(chat.draft || chat.draftFile?.name || ""), updatedAt: chat.updatedAt, subjectId: chat.subjectId, type: chat.type }))
    .sort((a, b) => b.updatedAt.localeCompare(a.updatedAt)));

  function makeChat(record = {}) {
    return { id: record.id || crypto.randomUUID(), title: record.title || "", revision: record.revision || 0,
      type: record.type || "chat", brief: record.brief || "",
      modelId: record.modelId || defaultModel(), subjectId: record.subjectId ?? null, messages: restoreMessages(record.messages),
      storedMessages: record.messages || [], storedUpdatedAt: record.updatedAt || "",
      updatedAt: record.updatedAt || new Date().toISOString(), draft: "", busy: false, dirty: false, moveOnly: false };
  }

  function receivePresentation(record) {
    const chat = chats.value.find(item => item.id === record.id);
    if (!chat) chats.value.unshift(makeChat(record));
    else if (record.revision >= chat.revision) Object.assign(chat, makeChat(record), { draft: chat.draft, busy: chat.busy });
    if (activeId.value === record.id) select(record.id);
  }

  function select(id) {
    const chat = chats.value.find(item => item.id === id);
    if (!chat) return;
    activeId.value = id;
    if (profile.value) write(activeKey, { owner: profile.value.id, id, subjectId: chat.subjectId });
  }

  function newChat(subjectId = null) {
    let chat = chats.value.find(item => item.type !== "presentation" && item.subjectId === subjectId && !item.title && !item.messages.length && !item.draft.trim() && !item.draftFile);
    if (!chat) {
      chats.value.unshift(makeChat({ subjectId }));
      chat = chats.value[0];
    }
    select(chat.id);
  }

  function journal() {
    if (!profile.value) return;
    const unsaved = chats.value.filter(chat => chat.dirty || saving.has(chat))
      .map(chat => ({ ...snapshot(chat), storedUpdatedAt: chat.storedUpdatedAt, ...(chat.moveOnly ? { moveOnly: true } : {}) }));
    write(journalKey(profile.value.id), unsaved.length ? unsaved : null);
  }

  // A titled draft has no server row until its first message. The composer edits draft directly.
  watch(() => profile.value && {
    owner: profile.value.id,
    rows: chats.value.filter(chat => !chat.revision && !chat.messages.length && chat.title).map(chat => ({
      id: chat.id, title: chat.title, draft: chat.draft, subjectId: chat.subjectId, modelId: chat.modelId, updatedAt: chat.updatedAt,
    })),
  }, state => {
    if (state) write(draftsKey(state.owner), state.rows.length ? state.rows : null);
  }, { flush: "sync" });

  function keepCopy(chat, remote) {
    const wasActive = chat.id === activeId.value;
    chat.id = crypto.randomUUID();
    chat.revision = 0;
    chat.dirty = true;
    chat.moveOnly = false;
    chat.title = chat.title.slice(0, 52).trimEnd() + " (копия)";
    if (remote) chats.value.push(makeChat(remote));
    if (wasActive) select(chat.id);
    journal();
  }

  function discard(id, owner) {
    const imported = read(importKey);
    if (imported?.owner === owner && imported.id === id) {
      for (const key of [...legacyKeys, importKey]) write(key, null);
    }
    if (profile.value?.id !== owner) {
      for (const key of [journalKey(owner), draftsKey(owner)]) {
        const pending = read(key);
        if (Array.isArray(pending)) {
          const remaining = pending.filter(entry => entry.id !== id);
          write(key, remaining.length ? remaining : null);
        }
      }
      return;
    }
    const index = chats.value.findIndex(chat => chat.id === id);
    if (index === -1) return;
    const { subjectId } = chats.value[index];
    const siblings = recent.value.filter(chat => chat.subjectId === subjectId);
    const position = siblings.findIndex(chat => chat.id === id);
    chats.value.splice(index, 1);
    if (activeId.value === id) {
      const neighbor = siblings[position + 1] || siblings[position - 1];
      if (neighbor) select(neighbor.id);
      else newChat(subjectId);
    }
    journal();
    if (!chats.value.some(chat => chat.dirty || saving.has(chat))) error.value = "";
  }

  async function save(chat, owner) {
    let retriedMove = false;
    while (chat.dirty && profile.value?.id === owner && chats.value.includes(chat)) {
      chat.dirty = false;
      try {
        const data = await request("/api/chats/save", snapshot(chat), owner);
        chat.revision = data.chat.revision;
        chat.storedMessages = data.chat.messages;
        chat.storedUpdatedAt = data.chat.updatedAt;
        if (!chat.dirty) {
          chat.updatedAt = data.chat.updatedAt;
          chat.moveOnly = false;
        }
      } catch (cause) {
        if (cause.code === "chat_deleted") {
          discard(chat.id, owner);
          return;
        }
        if (profile.value?.id !== owner || !chats.value.includes(chat)) return;
        if (cause.code === "revision_conflict") {
          const remote = cause.data.chat;
          if (canAdoptTitle(chat, remote)) {
            chat.title = remote.title;
            chat.revision = remote.revision;
            chat.storedMessages = remote.messages;
            chat.storedUpdatedAt = remote.updatedAt;
            chat.dirty = true;
            journal();
          } else if (chat.moveOnly && !chat.busy && remote) {
            const target = chat.subjectId;
            Object.assign(chat, makeChat(remote), { draft: chat.draft });
            if (chat.subjectId !== target && !retriedMove) {
              chat.subjectId = target;
              chat.moveOnly = true;
              chat.dirty = true;
              retriedMove = true;
            }
            if (activeId.value === chat.id) select(chat.id);
            journal();
          } else keepCopy(chat, remote);
          continue;
        }
        chat.dirty = true;
        error.value = cause.message;
        return;
      }
    }
  }

  function enqueue(chat) {
    if (!saving.has(chat)) {
      const owner = profile.value.id;
      const job = save(chat, owner).finally(() => {
        saving.delete(chat);
        if (profile.value?.id === owner) journal();
      });
      saving.set(chat, job);
    }
    return saving.get(chat);
  }

  function changed(chat, moveOnly = false) {
    if (!profile.value || !chats.value.includes(chat) || !chat.messages.length) return;
    if (!moveOnly) chat.moveOnly = false;
    if (!chat.title) chat.title = chatTitle(chat.messages.find(m => m.role === "user")?.text || "Диалог");
    chat.updatedAt = new Date().toISOString();
    chat.dirty = true;
    journal();
    if (!removing.has(chat) && !renaming.has(chat)) return enqueue(chat);
  }

  async function flush() {
    error.value = "";
    const owner = profile.value?.id;
    const pending = chats.value.map(chat => removing.get(chat) || renaming.get(chat)).filter(Boolean);
    if (pending.length) await Promise.allSettled(pending);
    if (profile.value?.id !== owner) return false;
    await Promise.all(chats.value.filter(chat => chat.dirty || saving.has(chat)).map(enqueue));
    return profile.value?.id === owner && !chats.value.some(chat => chat.dirty);
  }

  function checkOwner(owner) {
    if (!owner || profile.value?.id !== owner) throw new Error("Активный профиль изменился. Откройте историю заново.");
  }

  async function createSubject(name, id = crypto.randomUUID()) {
    const owner = profile.value?.id;
    checkOwner(owner);
    const { subject } = await request("/api/subjects/create", { id, name }, owner);
    checkOwner(owner);
    if (!subjects.value.some(item => item.id === subject.id)) subjects.value.push(subject);
    return subject;
  }

  async function renameSubject(id, name, expectedName) {
    const owner = profile.value?.id;
    checkOwner(owner);
    name = checkedName(name, 80);
    const subject = subjects.value.find(item => item.id === id);
    if (!subject) throw new Error("Предмет недоступен.");
    if (subject.name !== expectedName && subject.name !== name) throw nameConflict("subject_conflict");
    try {
      const result = await request("/api/subjects/rename", { id, name, expectedName }, owner);
      checkOwner(owner);
      subject.name = result.subject.name;
    } catch (cause) {
      checkOwner(owner);
      if (cause.code === "subject_conflict" && cause.data?.subject?.id === id) {
        subject.name = cause.data.subject.name;
        throw nameConflict(cause.code);
      }
      throw cause;
    }
  }

  function receiveTitle(chat, remote) {
    if (!chat.dirty && !chat.busy) {
      Object.assign(chat, makeChat(remote), { draft: chat.draft });
    } else if (sameStoredVersion(chat, remote)) {
      chat.title = remote.title;
      chat.revision = remote.revision;
    } else {
      // Both tabs edited the transcript. The outstanding model response belongs to the local copy.
      keepCopy(chat, remote);
    }
    if (activeId.value === chat.id) select(chat.id);
    journal();
  }

  async function renameRecord(chat, id, title, expectedTitle, owner) {
    const pending = saving.get(chat) || (!chat.revision && chat.messages.length && chat.dirty ? enqueue(chat) : null);
    if (pending) await pending;
    checkOwner(owner);
    if (!chats.value.includes(chat)) throw new Error("Этот чат уже удалён.");
    if (chat.id !== id || (chat.title !== expectedTitle && chat.title !== title)) throw nameConflict("title_conflict");
    if (!chat.revision) {
      if (chat.messages.length) throw new Error(error.value || "Не удалось сохранить чат перед переименованием.");
      chat.title = title;
      return;
    }
    try {
      const { chat: remote } = await request("/api/chats/rename", { id, title, expectedTitle }, owner);
      checkOwner(owner);
      if (chats.value.includes(chat)) receiveTitle(chat, remote);
    } catch (cause) {
      if (cause.code === "chat_deleted") discard(id, owner);
      checkOwner(owner);
      if (cause.code === "title_conflict" && cause.data?.chat?.id === id) {
        if (chats.value.includes(chat)) receiveTitle(chat, cause.data.chat);
        throw nameConflict(cause.code);
      }
      throw cause;
    }
  }

  async function renameChat(id, title, expectedTitle) {
    const owner = profile.value?.id;
    checkOwner(owner);
    title = checkedName(title, 200);
    const chat = chats.value.find(item => item.id === id);
    if (!chat) throw new Error("Чат недоступен.");
    if (chat.type === "presentation" && chat.busy) throw new Error("Дождитесь ответа перед переименованием презентации.");
    if (removing.has(chat)) throw new Error("Дождитесь завершения удаления чата.");
    if (renaming.has(chat)) throw new Error("Дождитесь завершения переименования чата.");
    const job = renameRecord(chat, id, title, expectedTitle, owner).finally(() => {
      renaming.delete(chat);
      if (profile.value?.id === owner && chats.value.includes(chat) && chat.dirty) enqueue(chat);
    });
    renaming.set(chat, job);
    await job;
  }

  async function moveChat(id, subjectId) {
    const owner = profile.value?.id;
    checkOwner(owner);
    const chat = chats.value.find(item => item.id === id);
    if (!chat) throw new Error("Чат недоступен.");
    if (removing.has(chat)) throw new Error("Дождитесь завершения удаления чата.");
    if (renaming.has(chat)) throw new Error("Дождитесь завершения переименования чата.");
    if (subjectId !== null && !subjects.value.some(item => item.id === subjectId)) throw new Error("Предмет недоступен.");
    if (chat.subjectId !== subjectId) {
      if (!chat.dirty && !chat.busy && !saving.has(chat)) chat.moveOnly = true;
      chat.subjectId = subjectId;
      if (activeId.value === id) select(id);
      if (!chat.messages.length) {
        chat.moveOnly = false;
        return;
      }
      await changed(chat, true);
    } else if (chat.dirty || saving.has(chat)) await enqueue(chat);
    checkOwner(owner);
    if (!chats.value.includes(chat)) throw new Error("Этот чат уже удалён.");
    if (chat.dirty) throw new Error(error.value || "Не удалось сохранить перемещение чата.");
    if (chat.id !== id) throw new Error("Чат изменился. Ваши сообщения сохранены в копии. Откройте исходный чат и повторите перемещение.");
    if (chat.subjectId !== subjectId) throw new Error("Расположение чата изменилось. Проверьте обновлённую историю и повторите перемещение.");
  }

  async function deleteRecord(chat, id, owner) {
    const conflictMessage = "Чат изменился. Просмотрите обновлённую версию и подтвердите удаление ещё раз.";
    const pending = saving.get(chat);
    if (pending) await pending;
    checkOwner(owner);
    if (!chats.value.includes(chat)) return;
    if (chat.id !== id) throw new Error(conflictMessage);
    const wasDirty = chat.dirty;
    try {
      const result = await request("/api/chats/delete", { id, revision: chat.revision }, owner);
      if (!result.deleted || result.id !== id) throw new Error("Сервер не подтвердил удаление чата.");
      discard(id, owner);
      checkOwner(owner);
    } catch (cause) {
      checkOwner(owner);
      if (cause.code === "revision_conflict" && cause.data?.chat) {
        if (chats.value.includes(chat)) {
          // A running answer still writes to this object. Preserve it separately from the newer server version.
          if (chat.busy || chat.dirty) keepCopy(chat, cause.data.chat);
          else Object.assign(chat, makeChat(cause.data.chat), { draft: chat.draft });
          if (activeId.value === chat.id) select(chat.id);
        }
        throw new Error(conflictMessage);
      }
      throw cause;
    } finally {
      if (profile.value?.id === owner && chats.value.includes(chat) && chat.dirty && (!wasDirty || chat.id !== id)) enqueue(chat);
    }
  }

  async function remove(id) {
    const owner = profile.value?.id;
    checkOwner(owner);
    const chat = chats.value.find(item => item.id === id);
    if (!chat) return;
    if (renaming.has(chat)) throw new Error("Дождитесь завершения переименования чата.");
    if (!removing.has(chat)) {
      const job = deleteRecord(chat, id, owner).finally(() => removing.delete(chat));
      removing.set(chat, job);
    }
    await removing.get(chat);
  }

  function clear() {
    profile.value = null;
    chats.value = [];
    subjects.value = [];
    activeId.value = "";
    error.value = "";
  }

  async function open(data) {
    clear();
    const owner = data.profile.id;
    const drafts = read(draftsKey(owner));
    profile.value = data.profile;
    subjects.value = data.subjects || [];
    chats.value = data.chats.map(makeChat);
    for (const row of Array.isArray(drafts) ? drafts : []) {
      if (row?.id && typeof row.title === "string" && row.title && typeof row.draft === "string"
          && !chats.value.some(chat => chat.id === row.id)) {
        chats.value.push({ ...makeChat(row), draft: row.draft });
      }
    }
    const pending = read(journalKey(owner));
    for (const entry of Array.isArray(pending) ? pending : []) {
      if (!entry?.id || !Array.isArray(entry.messages)) continue;
      const remote = data.chats.find(item => item.id === entry.id);
      if (remote && remote.modelId === entry.modelId && (entry.subjectId ?? null) === (remote.subjectId ?? null)
          && JSON.stringify(remote.messages) === JSON.stringify(entry.messages)) continue;
      const index = chats.value.findIndex(item => item.id === entry.id);
      const local = makeChat(entry);
      local.dirty = true;
      local.moveOnly = entry.moveOnly === true;
      local.storedUpdatedAt = entry.storedUpdatedAt || "";
      if (remote && !local.moveOnly) local.storedMessages = remote.messages;
      if (index === -1) chats.value.unshift(local);
      else chats.value.splice(index, 1, local);
    }
    const preferred = read(activeKey);
    let id = preferred?.owner === owner ? preferred.id : chats.value[0]?.id;
    let imported = null;
    const previous = read(importKey);
    if (data.profile.guest && (!previous?.owner || previous.owner === owner)) {
      const old = legacyKeys.map(read).find(value => Array.isArray(value) && value.length);
      if (old) {
        const legacyId = previous?.id || crypto.randomUUID();
        write(importKey, { owner, id: legacyId });
        imported = chats.value.find(chat => chat.id === legacyId);
        if (!imported) {
          chats.value.unshift(makeChat({ id: legacyId, messages: old }));
          imported = chats.value[0];
        }
        if (imported.messages.length) {
          id = imported.id;
          if (!imported.revision) changed(imported);
        }
      }
    }
    if (chats.value.some(chat => chat.id === id)) select(id);
    else newChat(preferred?.owner === owner && subjects.value.some(subject => subject.id === preferred.subjectId)
      ? preferred.subjectId : null);
    await flush();
    if (profile.value?.id !== owner) return;
    if (imported?.revision > 0 && !imported.dirty) {
      for (const key of [...legacyKeys, importKey]) write(key, null);
    }
    journal();
  }

  return { profile, active, recent, subjects, error, chats, open, clear, select, newChat, changed, flush,
    createSubject, renameSubject, renameChat, moveChat, remove, receivePresentation };
}
