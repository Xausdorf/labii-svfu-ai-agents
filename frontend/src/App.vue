<script setup>
import { dialogBackdrop } from "./dialog-backdrop.js";
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import ChatPanel from "./components/ChatPanel.vue";
import ChatSidebar from "./components/ChatSidebar.vue";
import AppearanceControls from "./components/AppearanceControls.vue";
import AccountView from "./components/AccountView.vue";
import HistoryActionDialog from "./components/HistoryActionDialog.vue";
import CourseMaterials from "./components/CourseMaterials.vue";
import HomeworkWorkspace from "./components/HomeworkWorkspace.vue";
import ScheduleCalendar from "./components/ScheduleCalendar.vue";
import PresentationLibrary from "./components/PresentationLibrary.vue";
import PresentationChat from "./components/PresentationChat.vue";
import { usePresentationChats } from "./presentation-chats.js";
import Icon from "./components/Icon.vue";
import { selectedModel } from "./chat-models.js";
import { connectionError } from "./chat-messages.js";
import { ownedCourseOptions } from "./course-options.js";
import { useChatHistory } from "./chat-history.js";
import { useCalendar } from "./use-calendar.js";
import { useWorkspaceClock } from "./use-workspace-clock.js";

const workspace = ref(null);
const directory = ref(null);
const loadError = ref("");
const screen = ref("chat");
const homeworkId = ref("");
const homeworkReviewOpen = ref(false);
const homeworkView = ref(null);
const materialsView = ref(null);
const compact = window.matchMedia("(max-width: 50rem)");
const pointerGlint = window.matchMedia("(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)");
function moveGlint(event) {
  if (!pointerGlint.matches || event.pointerType === "touch") return;
  const capsule = event.currentTarget;
  const bounds = capsule.getBoundingClientRect();
  capsule.style.setProperty("--glint-x", ((event.clientX - bounds.left) / bounds.width * 100).toFixed(1) + "%");
}
const narrow = ref(compact.matches);
const desktopOpen = ref(true);
const drawer = ref(null);
const calendarDialog = ref(null);
const menuButton = ref(null);
const drawerOpen = ref(false);
const changingAccount = ref(false);
const registrationOpen = ref(false);
const historyAction = ref(null);
const announcement = ref("");
const dropError = ref("");
let lastDrop = 0;
let actionOpener;
const sidebarPreference = "teaching-assistant.sidebar.v1";
const sessionEvent = "teaching-assistant.session-event";
let sessionVersion = 0;
let routeReady = false;
let routePosition = window.history.state?.assistantPosition ?? 0;
let returningToDialog = false;
try { desktopOpen.value = localStorage.getItem(sidebarPreference) !== "closed"; } catch { /* Use the default. */ }

async function request(url, options) {
  let response;
  try { response = await fetch(url, options); }
  catch (error) {
    if (options?.signal?.aborted) throw error;
    throw new Error(connectionError);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok || !data) {
    const error = new Error(data?.error || "Сервер не смог выполнить запрос.");
    error.status = response.status;
    error.code = data?.code;
    error.data = data;
    throw error;
  }
  return data;
}

function post(url, data, owner) {
  return request(url, {
    method: "POST", headers: { "Content-Type": "application/json", "X-Account-Id": owner }, body: JSON.stringify(data),
  });
}

const history = useChatHistory(post);
const presentations = usePresentationChats(history, post, () => directory.value);
const { decks: serverDecks, turns: presentationTurns } = presentations;
const { active, recent, subjects, profile, error: saveError } = history;
const { day: workspaceDay, now: workspaceNow } = useWorkspaceClock(workspace);
const calendarToday = computed(() => profile.value ? workspaceDay.value : "");
const calendar = useCalendar(request, calendarToday);
const { opened: calendarOpen, day: calendarDay, courseId: calendarCourse, range: calendarRange,
  hiddenGroups, previewLessons, previewState, result: calendarResult } = calendar;
const activeSubject = computed(() => subjects.value.find(subject => subject.id === active.value?.subjectId));
const labelledSubjects = computed(() => {
  const labels = new Map(ownedCourseOptions(workspace.value?.courses ?? [], subjects.value)
    .map(course => [course.id.slice("subject:".length), course.label]));
  return subjects.value.map(subject => ({ ...subject, name: labels.get(subject.id) || subject.name }));
});
const activeSubjectLabel = computed(() => labelledSubjects.value.find(course => course.id === activeSubject.value?.id)?.name);
const subjectHeader = computed(() => ["chat", "homework", "materials"].includes(screen.value) && activeSubject.value);
const activeDeck = computed(() => serverDecks.value.find(deck => deck.chatId === active.value?.id));
const chatTitle = computed(() => active.value?.title || active.value?.messages.find(message => message.role === "user")?.text || "");
const headerChat = computed(() => screen.value === "chat" && (narrow.value || !desktopOpen.value) && chatTitle.value);
const modelId = computed(() => selectedModel(directory.value, active.value?.modelId));
const reviewModels = computed(() => directory.value?.models || []);
const hasComposer = computed(() => profile.value && !profile.value.guest);
const answering = computed(() => history.chats.value.some(chat => chat.busy));
async function start(snapshot, useAddress = true) {
  const version = ++sessionVersion;
  routeReady = false;
  loadError.value = "";
  workspace.value = null;
  directory.value = null;
  calendarOpen.value = false;
  calendarCourse.value = "";
  calendarRange.value = null;
  hiddenGroups.value = [];
  try {
    // A first visit may create a guest cookie. Resolve the account before reading its catalog.
    const account = snapshot || await request("/api/account");
    if (version !== sessionVersion) return;
    registrationOpen.value = account.registrationOpen === true;
    const settingsReady = request("/api/workspace").then(async settings => {
      const models = ["local", "mixed", "contest"].includes(settings.mode) && !account.profile.guest
        ? await request("/api/models") : null;
      if (version !== sessionVersion) return;
      directory.value = models;
      workspace.value = settings;
    });
    await Promise.all([settingsReady, history.open(account)]);
    if (version === sessionVersion) {
      presentations.load(account);
      routeReady = true;
      if (useAddress) restoreRoute();
      else writeRoute("replaceState");
    }
  } catch (error) {
    if (version === sessionVersion) loadError.value = error.message;
  }
}

function chooseModel(id) {
  const chat = active.value;
  if (!chat || chat.busy || !directory.value?.models.some(model => model.id === id)) return;
  chat.modelId = id;
  if (chat.type !== "presentation") history.changed(chat);
}

async function createPresentation(fields) {
  const chat = await presentations.create(fields);
  navigate("chat", chat.id);
  if (!chat.messages.length) presentations.turn(chat, chat.brief);
}

function moveChat(id, subjectId) {
  const chat = history.chats.value.find(item => item.id === id);
  if (chat?.type !== "presentation") return history.moveChat(id, subjectId);
  if (chat.busy) throw new Error("Дождитесь ответа перед перемещением презентации.");
  return presentations.update("move", { chatId: id, subjectId, expectedRevision: chat.revision });
}

async function accountAction(command, data) {
  if (changingAccount.value || answering.value) throw new Error("Дождитесь завершения текущего запроса.");
  changingAccount.value = true;
  const owner = profile.value?.id, version = sessionVersion;
  try {
    if (!await history.flush()) throw new Error("Сначала сохраните текущий чат. " + saveError.value);
    const result = await post("/api/account/" + command, data, owner);
    if (profile.value?.id !== owner || version !== sessionVersion) return;
    if (command === "profile") profile.value = result.profile;
    else {
      try { localStorage.setItem(sessionEvent, crypto.randomUUID()); } catch { /* Storage may be disabled. */ }
      dropError.value = "";
      history.clear();
      screen.value = command === "logout" ? "account" : "chat";
      await start(result, false);
      if (profile.value?.id === result.profile.id) await focusView();
    }
  } catch (error) {
    if (command === "register" && error.code === "registration_closed" && version === sessionVersion)
      registrationOpen.value = false;
    throw error;
  } finally { changingAccount.value = false; }
}

function onStorage(event) {
  if (event.key !== sessionEvent) return;
  historyAction.value = null;
  calendarOpen.value = false;
  announcement.value = "";
  dropError.value = "";
  history.clear();
  screen.value = "chat";
  start(undefined, false);
}

function setDesktopOpen(open) {
  desktopOpen.value = open;
  try { localStorage.setItem(sidebarPreference, open ? "open" : "closed"); } catch { /* Keep this session's choice. */ }
}

async function openSidebar() {
  if (!drawer.value || drawer.value.open) return;
  drawer.value.showModal();
  drawerOpen.value = true;
  await nextTick();
  drawer.value?.querySelector("[data-sidebar-toggle]")?.focus();
}

function closeDrawer() {
  drawer.value?.close();
  drawerOpen.value = false;
  menuButton.value?.focus({ preventScroll: true });
}

async function openCalendar() {
  if (calendarOpen.value || changingAccount.value || historyAction.value) return;
  calendar.open();
  await nextTick();
  if (!calendarDialog.value || calendarDialog.value.open) return;
  calendarDialog.value.showModal();
  calendarDialog.value.querySelector("[data-close-calendar]")?.focus({ preventScroll: true });
}

async function refreshCourses(owner, version, refreshSubjects = false) {
  const settingsReady = request("/api/workspace").catch(() => null);
  const accountReady = refreshSubjects ? request("/api/account").catch(() => null) : null;
  const [settings, account] = await Promise.all([settingsReady, accountReady]);
  if (version !== sessionVersion || owner !== profile.value?.id) return;
  if (settings && workspace.value) workspace.value.courses = settings.courses;
  if (account?.profile?.id === owner && Array.isArray(account.subjects)) subjects.value = account.subjects;
}

async function changeCalendar(action, fields, owner = profile.value?.id) {
  const version = sessionVersion;
  if (!owner || owner !== profile.value?.id || changingAccount.value) throw new Error("Откройте календарь в текущем профиле.");
  let result;
  try {
    result = await post("/api/calendar/" + action, fields, owner);
  } catch (error) {
    if (version === sessionVersion && ["calendar_conflict", "calendar_deleted", "lesson_unavailable"].includes(error.code))
      calendar.refresh();
    if (["course_choice_required", "course_unavailable"].includes(error.code) && version === sessionVersion)
      await refreshCourses(owner, version, true);
    throw error;
  }
  if (version !== sessionVersion || profile.value?.id !== owner) return;
  calendar.refresh();
  const createsCourses = action === "save" && !fields.courseId
    || action === "apply" && fields.changes.some(change => change.action === "create" && !change.lesson.courseId);
  await refreshCourses(owner, version, createsCourses);
  return result;
}
const saveCalendarLesson = fields => changeCalendar("save", fields);
const deleteCalendarLesson = fields => changeCalendar("delete", fields);
const applyCalendarChanges = (changes, owner) => changeCalendar("apply", { changes }, owner);

async function linkCalendarCourse(data) {
  const owner = profile.value?.id, version = sessionVersion;
  if (!owner || profile.value.guest || changingAccount.value) throw new Error("Войдите в аккаунт, чтобы связать курсы.");
  const result = await post("/api/subjects/link-calendar", data, owner);
  if (version !== sessionVersion || profile.value?.id !== owner) return result;
  if (calendarCourse.value === data.courseId) calendarCourse.value = result.courseId;
  calendar.refresh();
  await refreshCourses(owner, version, data.subjectId === null);
  return result;
}

async function closeCalendar() {
  calendarDialog.value?.close();
  calendarOpen.value = false;
  await nextTick();
  if (narrow.value && !drawer.value?.open) menuButton.value?.focus({ preventScroll: true });
  else document.querySelector("#chat-sidebar")?.querySelector("[data-open-calendar]")?.focus({ preventScroll: true });
}

function writeRoute(method) {
  if (!routeReady || !active.value) return;
  const url = new URL(window.location.href);
  url.searchParams.set("chat", active.value.id);
  if (activeSubject.value) url.searchParams.set("subject", activeSubject.value.id);
  else url.searchParams.delete("subject");
  if (screen.value !== "chat") url.searchParams.set("view", screen.value);
  else url.searchParams.delete("view");
  if (screen.value === "homework" && homeworkId.value) url.searchParams.set("assignment", homeworkId.value);
  else url.searchParams.delete("assignment");
  if (screen.value === "homework" && homeworkReviewOpen.value) url.searchParams.set("review", "1");
  else url.searchParams.delete("review");
  if (url.href === window.location.href && window.history.state?.assistantPosition === routePosition) return;
  if (method === "pushState") routePosition++;
  window.history[method]({ ...window.history.state, assistantPosition: routePosition }, "", url);
}

function restoreRoute() {
  if (!routeReady || !profile.value) return;
  const params = new URLSearchParams(window.location.search);
  const id = params.get("chat");
  if (id && history.chats.value.some(chat => chat.id === id)) history.select(id);
  else if (params.has("subject")) history.newChat(subjects.value.find(item => item.id === params.get("subject"))?.id ?? null);
  const view = params.get("view");
  homeworkId.value = view === "homework" ? params.get("assignment") || "" : "";
  homeworkReviewOpen.value = Boolean(homeworkId.value) && params.get("review") === "1";
  screen.value = view === "homework" && profile.value.guest ? "account" : ["account", "homework", "materials"].includes(view) ? view : "chat";
  writeRoute("replaceState");
}

async function focusView() {
  if (drawer.value?.open) closeDrawer();
  await nextTick();
  const heading = document.querySelector({ account: "#account-heading", homework: "#homework-heading", materials: "#materials-heading", chat: ".chat-panel h1" }[screen.value]);
  if (heading) { heading.tabIndex = -1; heading.focus({ preventScroll: true }); }
}

function canLeaveView(target) {
  if (screen.value === "homework") return homeworkView.value?.canLeave() ?? true;
  if (screen.value === "materials" && target !== "materials") return materialsView.value?.canLeave() ?? true;
  return true;
}

function onPopState(event) {
  if (returningToDialog) { returningToDialog = false; return; }
  const position = event.state?.assistantPosition;
  const dialog = document.activeElement?.closest?.("dialog[open]");
  if (dialog?.open) {
    // Give the top dialog its usual Escape/unsaved-changes behavior before changing chats.
    if (Number.isInteger(position) && position !== routePosition) {
      returningToDialog = true;
      window.history.go(routePosition - position);
    } else writeRoute("pushState");
    if (typeof dialog.requestClose === "function") dialog.requestClose();
    else if (dialog.dispatchEvent(new Event("cancel", { cancelable: true }))) dialog.close();
    return;
  }
  if (!canLeaveView()) {
    if (Number.isInteger(position) && position !== routePosition) {
      returningToDialog = true;
      window.history.go(routePosition - position);
    } else writeRoute("pushState");
    return;
  }
  if (Number.isInteger(position)) routePosition = position;
  restoreRoute();
  focusView();
}

async function navigate(target, id, openReview = false) {
  if (changingAccount.value || !profile.value) return;
  if (!canLeaveView(target)) return;
  const previousSubjectId = activeSubject.value?.id;
  if (target === "subject") {
    const draft = history.chats.value.find(chat => chat.type !== "presentation" && chat.subjectId === (id ?? null) && !chat.messages.length && !chat.title);
    if (draft) history.select(draft.id);
    else history.newChat(id ?? null);
  } else if (target === "all-homework" || target === "all-materials") {
    if (activeSubject.value) history.newChat();
    target = target === "all-homework" ? "homework" : "materials";
  } else if (target === "new") history.newChat(id || null);
  else if (target === "chat" && id) history.select(id);
  homeworkId.value = target === "homework" ? id || "" : "";
  homeworkReviewOpen.value = target === "homework" && Boolean(id) && openReview;
  screen.value = ["account", "homework", "materials"].includes(target) ? target : "chat";
  writeRoute("pushState");
  if (target === "subject") {
    await nextTick();
    const sidebar = document.querySelector("#chat-sidebar");
    const previous = !id && previousSubjectId && sidebar?.querySelector(`[data-open-subject="${previousSubjectId}"]`);
    const focusTarget = (previous?.getClientRects?.().length ? previous : null) || sidebar?.querySelector(id ? "[data-leave-subject]" : "[data-all-subjects]")
      || sidebar?.querySelector("[data-subjects-shortcut]");
    focusTarget?.focus({ preventScroll: true });
    return;
  }
  return focusView();
}

// Moving or deleting a chat can change its route without a navigation click.
watch([() => active.value?.id, () => active.value?.subjectId], () => writeRoute("replaceState"));
watch([screen, chatTitle, activeSubject], () => {
  const name = screen.value === "account" ? "Личный кабинет" : screen.value === "homework" ? "Задания"
    : screen.value === "materials" ? "Материалы курса"
    : chatTitle.value || activeSubject.value?.name || "Новый чат";
  document.title = name + " · Ассистент преподавателя";
}, { immediate: true });

function focusComposer() { document.getElementById("chat-question")?.focus(); }

function openHistoryAction(kind, id) {
  if (!profile.value || changingAccount.value || historyAction.value) return;
  const action = { kind, id: id || crypto.randomUUID(), owner: profile.value.id };
  if (kind === "rename-subject") {
    const subject = subjects.value.find(item => item.id === id);
    if (!subject) return;
    action.title = subject.name;
    action.expectedName = subject.name;
  } else if (kind !== "create") {
    const chat = recent.value.find(item => item.id === id);
    if (!chat) return;
    action.title = chat.title || "Новый чат";
    action.subjectId = chat.subjectId || null;
    if (kind === "delete") action.linkedChat = chat.type === "presentation";
    if (kind === "rename-chat") action.expectedName = history.chats.value.find(item => item.id === id).title;
  }
  actionOpener = document.activeElement;
  announcement.value = "";
  dropError.value = "";
  historyAction.value = action;
}

async function dropChat(id, subjectId) {
  const owner = profile.value?.id;
  if (!owner || changingAccount.value || historyAction.value) return;
  const move = ++lastDrop;
  dropError.value = "";
  announcement.value = "";
  try {
    await moveChat(id, subjectId);
    if (move === lastDrop && owner === profile.value?.id) announcement.value = actionAnnouncements.move;
  } catch (error) {
    if (move === lastDrop && owner === profile.value?.id && (drawerOpen.value || error.message !== saveError.value)) {
      dropError.value = error.message;
    }
  }
}

const sidebarActions = {
  "open-subject": id => navigate("subject", id),
  "leave-subject": () => navigate("subject"),
  "open-all-homework": () => navigate("all-homework"),
  "open-all-materials": () => navigate("all-materials"),
  "open-calendar": openCalendar,
  "retry-calendar": () => calendar.retryPreview(),
  "create-subject": () => openHistoryAction("create"),
  "rename-subject": id => openHistoryAction("rename-subject", id),
  "rename-chat": id => openHistoryAction("rename-chat", id),
  "move-chat": id => openHistoryAction("move", id),
  "drop-chat": dropChat,
  "dismiss-move-error": () => { dropError.value = ""; },
  "delete-chat": id => openHistoryAction("delete", id),
};

async function submitHistoryAction(action, value) {
  if (action.owner !== profile.value?.id) throw new Error("Профиль изменился. Откройте историю ещё раз.");
  const version = sessionVersion;
  if (action.kind === "create") {
    const subject = await history.createSubject(value, action.id);
    await refreshCourses(action.owner, version);
    return subject;
  }
  if (action.kind === "move") return moveChat(action.id, value);
  try {
    if (action.kind === "rename-chat") return await history.renameChat(action.id, value, action.expectedName);
    if (action.kind === "rename-subject") {
      await history.renameSubject(action.id, value, action.expectedName);
      calendar.refresh();
      await refreshCourses(action.owner, version);
      return;
    }
    if (action.kind === "delete") return action.linkedChat ? await presentations.remove(action.id) : await history.remove(action.id);
    throw new Error("Действие с историей недоступно.");
  } catch (error) {
    if (action.owner !== profile.value?.id) throw error;
    if (error.code === "subject_conflict") action.expectedName = subjects.value.find(item => item.id === action.id)?.name;
    if (error.code === "title_conflict") action.expectedName = history.chats.value.find(item => item.id === action.id)?.title;
    if (action.kind === "delete") action.title = recent.value.find(item => item.id === action.id)?.title || action.title;
    throw error;
  }
}

const actionAnnouncements = {
  move: "Чат перемещён.", delete: "Чат удалён.", "rename-subject": "Курс переименован.", "rename-chat": "Чат переименован.",
};

async function finishHistoryAction(done, result) {
  const action = historyAction.value;
  const opener = actionOpener;
  historyAction.value = null;
  actionOpener = null;
  if (!action || action.owner !== profile.value?.id) return;
  if (done && action.kind === "create") {
    await navigate("new", result.id);
    return;
  }
  if (done) announcement.value = actionAnnouncements[action.kind];
  await nextTick();
  if ((!done || action.kind.startsWith("rename-")) && opener?.isConnected) opener.focus({ preventScroll: true });
  else if (narrow.value && !drawer.value?.open) menuButton.value?.focus();
  else {
    const sidebar = document.querySelector("#chat-sidebar");
    const target = sidebar?.querySelector('button[aria-current="page"]') || sidebar?.querySelector(".new-chat");
    target?.focus({ preventScroll: true });
  }
}

function onResize(event) {
  if (!event.matches && drawer.value?.open) closeDrawer();
  narrow.value = event.matches;
}
onMounted(() => {
  compact.addEventListener("change", onResize);
  window.addEventListener("storage", onStorage);
  window.addEventListener("popstate", onPopState);
  start();
});
onUnmounted(() => {
  compact.removeEventListener("change", onResize);
  window.removeEventListener("storage", onStorage);
  window.removeEventListener("popstate", onPopState);
});
</script>

<template>
  <div class="app-shell" :class="{ 'has-sidebar': !narrow && profile, 'has-rail': !desktopOpen }">
    <div class="opal-field" aria-hidden="true"><i></i><i></i><i></i></div>
    <a v-if="screen === 'chat' && workspace && active && hasComposer" class="skip-composer" href="#chat-question" @click.prevent="focusComposer">К сообщению</a>
    <div v-if="!narrow && profile" id="chat-sidebar" class="sidebar-column">
      <ChatSidebar :chats="recent" :subjects="labelledSubjects" :active-id="active?.id" :active-subject-id="active?.subjectId"
        :move-error="dropError"
        :calendar-today="calendarToday" :calendar-now="workspaceNow" :calendar-lessons="previewLessons"
        :calendar-loading="previewState.loading" :calendar-error="previewState.error"
        :is-account="screen === 'account'" :is-homework="screen === 'homework'" :show-homework="!profile.guest" :is-materials="screen === 'materials'" show-materials :collapsed="!desktopOpen"
        :display-name="profile.guest ? '' : profile.displayName"
        v-on="sidebarActions"
        @account="navigate('account')" @open-homework="navigate('homework')" @open-materials="navigate('materials')" @new-chat="navigate('new', $event)" @open-chat="navigate('chat', $event)" @toggle="setDesktopOpen(!desktopOpen)" />
    </div>
    <dialog v-if="narrow && profile" id="chat-sidebar" ref="drawer" class="mobile-drawer" aria-label="История и личный кабинет"
      v-on="dialogBackdrop" @cancel.prevent="closeDrawer" @close="drawerOpen = false">
      <ChatSidebar mobile :chats="recent" :subjects="labelledSubjects" :active-id="active?.id" :active-subject-id="active?.subjectId"
        :move-error="dropError"
        :calendar-today="calendarToday" :calendar-now="workspaceNow" :calendar-lessons="previewLessons"
        :calendar-loading="previewState.loading" :calendar-error="previewState.error"
        :is-account="screen === 'account'" :is-homework="screen === 'homework'" :show-homework="!profile.guest" :is-materials="screen === 'materials'" show-materials
        :display-name="profile.guest ? '' : profile.displayName"
        v-on="sidebarActions"
        @account="navigate('account')" @open-homework="navigate('homework')" @open-materials="navigate('materials')" @new-chat="navigate('new', $event)" @open-chat="navigate('chat', $event)" @toggle="closeDrawer" />
    </dialog>
    <main class="workspace" aria-label="Помощник преподавателя вуза">
      <header class="workspace-bar" :class="{ 'subject-bar': subjectHeader }">
        <button v-if="profile && narrow" ref="menuButton" class="open-sidebar glass-surface" aria-controls="chat-sidebar"
          aria-haspopup="dialog" :aria-expanded="drawerOpen" aria-label="Открыть историю чатов и личный кабинет" title="История чатов и личный кабинет" @click="openSidebar">
          <Icon name="panel" />
        </button>
        <div v-if="subjectHeader" class="current-subject subject-identity glass-surface">
          <button type="button" class="leave-subject" title="Выйти из курса" aria-label="Выйти из курса"
            @click="navigate('new')"><i aria-hidden="true"></i></button>
          <span :title="activeSubjectLabel"><span class="sr-only">Курс — </span>{{ activeSubjectLabel }}</span>
        </div>
        <div v-else-if="headerChat" class="current-subject current-chat" :title="chatTitle"><span>{{ chatTitle }}</span></div>
        <div class="appearance-control glass-surface" role="group" aria-label="Оформление чата"
          @pointermove="moveGlint" @pointerleave="$event.currentTarget.style.removeProperty('--glint-x')"><AppearanceControls /></div>
      </header>
      <p v-if="loadError" class="connection-error" role="alert">{{ loadError }} <button @click="start()">Повторить</button></p>
      <p v-if="saveError" class="connection-error" role="alert">История пока не сохранена. {{ saveError }} <button @click="history.flush">Повторить</button></p>
      <AccountView v-if="screen === 'account' && profile" :profile="profile" :chat-busy="answering"
        :action="accountAction" :registration-open="registrationOpen" :support-email="workspace?.supportEmail" @back="navigate('chat')" />
      <CourseMaterials v-else-if="screen === 'materials' && profile" ref="materialsView" :key="profile.id + '/' + (activeSubject?.id ?? '')" :guest="profile.guest"
        :subjects="subjects" :subject-id="activeSubject?.id" :workspace-courses="workspace?.courses" :link-course="linkCalendarCourse"
        :call="(action, data) => post('/api/course-materials/' + action, data, profile.id)" @login="navigate('account')" />
      <HomeworkWorkspace v-else-if="screen === 'homework' && profile && !profile.guest && workspace" ref="homeworkView" :key="profile.id"
        :selected="homeworkId" :review-on-open="homeworkReviewOpen" :subject="activeSubject" :courses="workspace.courses"
        :models="reviewModels" :model="modelId || workspace.model" :call="(action, data) => post('/api/homework/' + action, data, profile.id)"
        @open="navigate('homework', $event)" />
      <PresentationChat v-else-if="active?.type === 'presentation' && profile && workspace" :key="profile.id + '/' + active.id" :chat="active"
        :profile="profile" :models="directory?.models" :model-id="modelId" @select-model="chooseModel" :deck="activeDeck" :turn="presentationTurns.get(active.id)" :send="presentations.turn"
        :save="presentations.update" @login="navigate('account')" />
      <ChatPanel v-else-if="active && workspace && profile" :key="profile.id + '/' + active.id" :chat="active" :persist="history.changed"
        :profile="profile" :directory="directory" @select-model="chooseModel" :apply-calendar="applyCalendarChanges"
        :day="workspaceDay"
        :courses="workspace.courses" :request="request" @login="navigate('account')" @open-homework="navigate('homework', $event)"
        @review-homework="navigate('homework', $event, true)">
        <template #presentations="{ compact: compactLibrary }">
          <PresentationLibrary :guest="profile.guest" :key="profile.id" :owner="profile.id" :compact="compactLibrary"
            :models="directory?.models" :model-id="modelId" :subjects="labelledSubjects" :subject-id="active.subjectId"
            :server-decks="serverDecks" @login="navigate('account')" :create-chat="createPresentation" :remove-chat="presentations.remove" @open-chat="navigate('chat', $event)" />
        </template>
      </ChatPanel>
      <p v-else-if="!loadError" class="workspace-loading" role="status">Открываем чат…</p>
    </main>
    <p role="status" class="sr-only">{{ announcement }}</p>
    <dialog v-if="calendarOpen" ref="calendarDialog" class="calendar-dialog glass-surface" aria-labelledby="schedule-calendar-heading"
      v-on="dialogBackdrop" @cancel.prevent="closeCalendar">
      <ScheduleCalendar v-model:day="calendarDay" v-model:course-id="calendarCourse" v-model:range="calendarRange" v-model:hidden-groups="hiddenGroups"
        :today="calendarToday" :now="workspaceNow" :courses="workspace.courses" :subjects="subjects"
        :lessons="calendarResult.lessons" :loading="calendarResult.loading" :error="calendarResult.error"
        :save-lesson="saveCalendarLesson" :delete-lesson="deleteCalendarLesson"
        :profile="profile" :model-id="modelId" :request="request" :apply-calendar="applyCalendarChanges"
        @retry="calendar.retry" @close="closeCalendar" />
    </dialog>
    <HistoryActionDialog v-if="historyAction" :action="historyAction" :subjects="labelledSubjects" :submit="submitHistoryAction"
      @cancel="finishHistoryAction(false)" @done="finishHistoryAction(true, $event)" />
  </div>
</template>

<style scoped>
.app-shell { --frame-gap: .75rem; display: grid; grid-template-columns: minmax(0, 1fr); }
.app-shell.has-sidebar { grid-template-columns: 17rem minmax(0, 1fr); }
.app-shell.has-sidebar.has-rail { grid-template-columns: 4.75rem minmax(0, 1fr); }
.app-shell > .workspace { min-width: 0; }
.skip-composer {
  position: fixed; inset: .75rem auto auto .75rem; z-index: 5; transform: translateY(calc(-100% - 1rem));
  border-radius: var(--control-radius); padding: .55rem 1rem; background: var(--surface); color: var(--ink);
}
.skip-composer:focus { transform: none; }
.workspace-bar {
  display: flex; align-items: center; gap: .45rem; flex: none; align-self: center;
  width: calc(100% - 2 * var(--frame-gap));
  margin: var(--frame-gap) 0 .45rem; padding: .3rem .45rem;
  min-height: 3.65rem; border-radius: 100vmax;
}
.workspace-bar .appearance-control {
  flex: 0 1 auto; flex-wrap: nowrap; gap: 0; min-width: 0; max-width: 100%;
  margin-inline-start: auto; padding: 2px; border-radius: 999px;
}
.current-subject { display: flex; align-items: center; gap: .5rem; min-width: 0; color: var(--secondary); }
.current-subject > span { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.current-chat { color: var(--ink); font-weight: 600; }
.current-subject .icon { width: 1rem; height: 1rem; }
.workspace-bar.subject-bar { z-index: 1; gap: .65rem; }
.subject-bar .appearance-control { flex: none; }
.subject-identity { flex: 0 1 auto; gap: .25rem; padding: 2px .95rem 2px 2px; border-radius: 999px;
  color: var(--ink); font-size: clamp(1.05rem, 2vw, 1.3rem);
  font-weight: 580; letter-spacing: -.025em; }
.leave-subject { flex: none; display: grid; place-items: center; width: 2.75rem; height: 2.75rem;
  padding: 0; border: 0; background: transparent; border-radius: 50%; color: var(--secondary); }
.leave-subject:hover, .subject-bar .open-sidebar:hover { color: var(--accent); background: var(--control-hover); }
.leave-subject i { width: .56rem; height: .56rem; transform: rotate(-135deg); border: solid currentColor; border-width: 1.7px 1.7px 0 0; }
.subject-identity > span { min-width: 0; }
.workspace-loading { margin: auto; color: var(--secondary); }
.calendar-dialog {
  width: min(78rem, calc(100% - 2rem)); height: min(52rem, calc(100dvh - 2rem)); max-width: none; max-height: none;
  padding: 0; overflow: hidden; border-radius: var(--panel-radius); color: var(--ink);
}
.calendar-dialog::backdrop { background: var(--scrim); }
@media (prefers-reduced-motion: no-preference) {
  .calendar-dialog[open] { animation: calendar-open 165ms cubic-bezier(.2,.75,.25,1); }
  @keyframes calendar-open { from { opacity: 0; transform: translateY(.35rem); } }
}
@media (max-width: 42rem) {
  .calendar-dialog {
    width: 100%; height: 100dvh; padding: env(safe-area-inset-top) env(safe-area-inset-right) env(safe-area-inset-bottom) env(safe-area-inset-left);
    border: 0; border-radius: 0;
  }
}
.sidebar-column {
  min-width: 0; height: 100vh; height: 100dvh;
  padding: max(var(--frame-gap), env(safe-area-inset-top)) .5rem max(var(--frame-gap), env(safe-area-inset-bottom)) max(var(--frame-gap), env(safe-area-inset-left));
}
.open-sidebar {
  display: grid; place-items: center; flex: none; width: max(44px, 2.75rem); height: max(44px, 2.75rem);
  padding: 0; color: var(--ink); border-radius: 50%;
}
.open-sidebar:hover { color: var(--accent); }
.open-sidebar .icon { width: 1.25rem; height: 1.25rem; }
.mobile-drawer {
  --drawer-top: max(var(--frame-gap), env(safe-area-inset-top));
  --drawer-bottom: max(var(--frame-gap), env(safe-area-inset-bottom));
  --drawer-left: max(var(--frame-gap), env(safe-area-inset-left));
  position: fixed; inset: var(--drawer-top) auto auto var(--drawer-left);
  width: min(18rem, calc(100% - var(--drawer-left) - max(1.5rem, env(safe-area-inset-right))));
  height: calc(100dvh - var(--drawer-top) - var(--drawer-bottom)); max-height: none; max-width: none;
  padding: 0; margin: 0; border: 0; overflow: visible; color: var(--ink); background: transparent;
}
.mobile-drawer::backdrop { background: var(--scrim); }
@media (prefers-reduced-motion: no-preference) {
  .app-shell.has-sidebar { transition: grid-template-columns 220ms cubic-bezier(.2,.75,.25,1); }
  .mobile-drawer {
    transform: translateX(calc(-100% - var(--drawer-left)));
    transition: transform 170ms ease-in, display 170ms allow-discrete, overlay 170ms allow-discrete;
  }
  .mobile-drawer[open] {
    transform: translateX(0);
    transition: transform 220ms cubic-bezier(.2,.75,.25,1), display 220ms allow-discrete, overlay 220ms allow-discrete;
  }
  .mobile-drawer::backdrop {
    opacity: 0;
    transition: opacity 170ms ease-out, display 170ms allow-discrete, overlay 170ms allow-discrete;
  }
  .mobile-drawer[open]::backdrop { opacity: 1; }
  @starting-style {
    .mobile-drawer[open] { transform: translateX(calc(-100% - var(--drawer-left))); }
    .mobile-drawer[open]::backdrop { opacity: 0; }
  }
}
@media (max-width: 32rem) {
  .app-shell { --frame-gap: .5rem; }
  .current-subject { padding-inline: .25rem; }
}
@media (max-width: 38rem) {
  .workspace-bar { padding: .2rem; gap: 0; min-height: 3.15rem; }
  .workspace-bar.subject-bar { gap: .45rem; }
  .subject-bar .subject-identity { padding: 2px .65rem 2px 2px; gap: 0; }
  .subject-bar :deep(.low-vision-toggle) { width: 2.75rem; padding: 0; }
  .subject-bar :deep(.vision-label), .subject-bar :deep(.vision-short), .subject-bar :deep(.vision-check) { display: none; }
  .subject-bar :deep(.vision-symbol) { display: inline; }
}
</style>
