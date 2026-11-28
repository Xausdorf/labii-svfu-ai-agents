import { ref, watch } from "vue";

const minute = 60_000;
const yakutskOffset = 9 * 60 * minute;

export function useWorkspaceClock(workspace, {
  now: readTime = Date.now, setTimeout: schedule = globalThis.setTimeout, clearTimeout: cancel = globalThis.clearTimeout,
} = {}) {
  const day = ref("");
  const now = ref("");

  watch(workspace, (settings, _, onCleanup) => {
    day.value = settings?.day || "";
    now.value = settings?.now || "";
    if (settings?.clockMode !== "live") return;
    const serverTime = Date.parse(settings.now);
    if (!Number.isFinite(serverTime)) return;

    const offset = serverTime - readTime();
    let timer;
    function tick() {
      if (timer !== undefined) cancel(timer);
      const stamp = readTime() + offset;
      now.value = new Date(stamp).toISOString();
      day.value = new Date(stamp + yakutskOffset).toISOString().slice(0, 10);
      timer = schedule(tick, minute - stamp % minute);
    }
    const page = globalThis.document;
    const view = globalThis.window;
    function onVisibility() {
      if (!page.hidden) tick();
    }
    tick();
    view?.addEventListener?.("focus", tick);
    page?.addEventListener?.("visibilitychange", onVisibility);
    onCleanup(() => {
      cancel(timer);
      view?.removeEventListener?.("focus", tick);
      page?.removeEventListener?.("visibilitychange", onVisibility);
    });
  }, { immediate: true, flush: "sync" });

  return { day, now };
}
