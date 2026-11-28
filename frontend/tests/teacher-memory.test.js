import assert from "node:assert/strict";
import test from "node:test";
import { createRenderer, nextTick, ssrContextKey } from "vue";
import { createServer } from "vite";

test("кабинет гостя и преподавателя запрашивает и изменяет заметки только своего профиля", async t => {
  const vite = await createServer({ appType: "custom", logLevel: "silent", server: { middlewareMode: true, hmr: false } });
  t.after(() => vite.close());
  const { default: TeacherMemory } = await vite.ssrLoadModule("/src/components/TeacherMemory.vue");
  const renderer = createRenderer({
    createComment: () => ({}), insert() {}, remove() {}, parentNode: () => null, nextSibling: () => null,
  });
  const calls = [];
  function mount(owner) {
    const app = renderer.createApp({ ...TeacherMemory, render: () => null }, {
      owner, subjects: [{ id: "cs", name: "Алгоритмы" }],
      post: (...args) => new Promise((resolve, reject) => calls.push({ args, resolve, reject })),
    });
    app.provide(ssrContextKey, { modules: new Set() });
    return { state: app.mount({}).$.setupState, unmount: () => app.unmount() };
  }

  const guest = mount("guest");
  assert.deepEqual(calls[0].args, ["/api/memory/list", {}, "guest"]);
  guest.unmount();
  const teacher = mount("teacher");
  t.after(teacher.unmount);
  const { state } = teacher;
  assert.deepEqual(calls[1].args, ["/api/memory/list", {}, "teacher"]);
  calls[1].resolve({ memories: [] });
  calls[0].resolve({ memories: [{ id: "old", text: "Гостевая заметка", subjectId: null }] });
  await nextTick();
  assert.equal(state.ready, true);
  assert.deepEqual(state.memories, []);

  await state.edit(true);
  for (const scope of ["cs", ""]) {
    state.text = "  Разбирать примеры  ";
    state.subjectId = scope;
    const save = state.save();
    const call = calls.at(-1);
    assert.deepEqual(call.args, ["/api/memory/save", { text: "Разбирать примеры", subjectId: scope || null }, "teacher"]);
    call.resolve({ memory: { ...call.args[1], id: scope || "all" } });
    await save;
    assert.equal(state.editing, false);
    await state.edit(true);
  }
  await state.edit(false);
  assert.deepEqual(state.memories.map(m => m.id), ["all", "cs"]);
  const failed = state.remove("cs");
  calls.at(-1).reject(new Error("Нет связи"));
  await failed;
  assert.equal(state.error, "Нет связи");
  assert.equal(state.memories.length, 2);
  const deletion = state.remove("cs");
  assert.deepEqual(calls.at(-1).args, ["/api/memory/delete", { id: "cs" }, "teacher"]);
  calls.at(-1).resolve({ deleted: true });
  await deletion;
  assert.deepEqual(state.memories.map(m => m.id), ["all"]);
});
