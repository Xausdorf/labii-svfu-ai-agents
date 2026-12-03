<script setup>
import { dialogBackdrop } from "../dialog-backdrop.js";
import { computed, onMounted, ref } from "vue";

const props = defineProps({
  action: { type: Object, required: true },
  subjects: { type: Array, default: () => [] },
  submit: { type: Function, required: true },
});
const emit = defineEmits(["cancel", "done"]);
const dialog = ref(null);
const initialControl = ref(null);
const cancelButton = ref(null);
const actions = {
  create: { heading: "Новый предмет", button: "Создать", pending: "Создаём…", field: "Название предмета", inputId: "subject-name", max: 80 },
  "rename-subject": { heading: "Переименовать предмет", button: "Сохранить", pending: "Сохраняем…", field: "Название предмета", inputId: "subject-name", max: 80 },
  "rename-chat": { heading: "Переименовать чат", button: "Сохранить", pending: "Сохраняем…", field: "Название чата", inputId: "chat-name", max: 200 },
  move: { heading: "Переместить чат", button: "Переместить", pending: "Перемещаем…" },
  delete: { heading: "Удалить чат?", button: "Удалить", pending: "Удаляем…" },
  "delete-presentation": { heading: "Удалить презентацию?", button: "Удалить", pending: "Удаляем…" },
};
const form = computed(() => actions[props.action.kind]);
const name = ref(props.action.kind.startsWith("rename-") ? props.action.title : "");
const destination = ref(props.action.subjectId || "");
const pending = ref(false);
const error = ref("");
const ready = computed(() => {
  if (form.value.field) {
    const value = name.value.trim();
    return value.length > 0 && value.length <= form.value.max && value !== props.action.expectedName;
  }
  if (props.action.kind === "move") return (destination.value || null) !== props.action.subjectId;
  return true;
});

onMounted(() => {
  dialog.value.showModal();
  (initialControl.value || cancelButton.value).focus();
  if (props.action.kind.startsWith("rename-")) initialControl.value.select?.();
});

function cancel() {
  if (pending.value) return;
  dialog.value.close();
  emit("cancel");
}

async function confirm() {
  if (!ready.value || pending.value) return;
  pending.value = true;
  error.value = "";
  try {
    const value = form.value.field ? name.value.trim() : destination.value || null;
    const result = await props.submit(props.action, value);
    if (dialog.value) {
      dialog.value.close();
      emit("done", result);
    }
  } catch (cause) {
    error.value = ["subject_conflict", "title_conflict"].includes(cause.code) && props.action.expectedName
      ? "Текущее название — «" + props.action.expectedName + "». Нажмите «Сохранить», чтобы заменить его."
      : cause.message;
  } finally { pending.value = false; }
}
</script>

<template>
  <dialog ref="dialog" class="history-dialog glass-surface" aria-labelledby="history-action-heading"
    :aria-describedby="form.field ? undefined : 'history-action-detail'"
    v-on="dialogBackdrop" @cancel.prevent="cancel">
    <form :aria-busy="pending" @submit.prevent="confirm">
      <h2 id="history-action-heading">{{ form.heading }}</h2>
      <template v-if="form.field">
        <label :for="form.inputId">{{ form.field }}</label>
        <input :id="form.inputId" ref="initialControl" :value="name" required :maxlength="form.max" autocomplete="off"
          :disabled="pending" @input="name = $event.target.value" />
      </template>
      <template v-else-if="action.kind === 'move'">
        <p id="history-action-detail">«{{ action.title }}»</p>
        <label for="chat-destination">Куда переместить</label>
        <select id="chat-destination" ref="initialControl" :value="destination" :disabled="pending"
          @change="destination = $event.target.value">
          <option value="">Общая история</option>
          <option v-for="subject in subjects" :key="subject.id" :value="subject.id">{{ subject.name }}</option>
        </select>
      </template>
      <p v-else-if="action.linkedChat" id="history-action-detail">Презентация «{{ action.title }}» и её переписка будут удалены.</p>
      <p v-else-if="action.kind === 'delete-presentation'" id="history-action-detail">«{{ action.title }}» и все её слайды будут удалены из этого браузера.</p>
      <p v-else id="history-action-detail">Переписка «{{ action.title }}» будет удалена без возможности восстановления.</p>
      <p v-if="error" class="action-error" role="alert">{{ error }}</p>
      <div class="dialog-actions">
        <button ref="cancelButton" type="button" :disabled="pending" @click="cancel">Отмена</button>
        <button type="submit" class="primary" :class="{ destructive: action.kind.startsWith('delete') }"
          :disabled="pending || !ready">{{ pending ? form.pending : form.button }}</button>
      </div>
    </form>
  </dialog>
</template>

<style scoped>
.history-dialog {
  width: min(25rem, calc(100% - 2rem)); max-height: calc(100dvh - 2rem); padding: 0;
  color: var(--ink); border-radius: var(--panel-radius); overscroll-behavior: contain;
}
.history-dialog::backdrop { background: var(--scrim); }
form { padding: clamp(1rem, 5vw, 1.5rem); }
h2 { margin: 0 0 1rem; font-size: 1.45rem; line-height: 1.2; font-weight: 620; letter-spacing: -.015em; }
p { color: var(--secondary); overflow-wrap: anywhere; }
p + label { margin-top: .95rem; }
label { display: block; margin-bottom: .35rem; color: var(--secondary); font-weight: 570; }
input, select {
  display: block; width: 100%; min-width: 0; min-height: 2.75rem; padding: .5rem .7rem;
  font: inherit; color: var(--ink); background: var(--control-surface);
  border: 1px solid var(--control-border); border-radius: var(--control-radius);
}
input:focus-visible, select:focus-visible { border-color: var(--focus); }
select option { color: var(--ink); background: var(--surface); }
.action-error { margin-top: .8rem; color: var(--error); }
.dialog-actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: .5rem; margin-top: 1.4rem; }
button { min-height: 2.75rem; padding: .45rem .9rem; border: 1px solid transparent; border-radius: var(--control-radius); background: transparent; }
button:hover:enabled { background: var(--control-hover); }
button.primary { font-weight: 580; background: var(--primary-fill); color: var(--on-accent); box-shadow: var(--primary-shadow); }
button.primary:hover:enabled { background: var(--button-hover); }
button.destructive { color: var(--surface); background: var(--error); }
button.destructive:hover:enabled { background: color-mix(in srgb, var(--error) 80%, var(--ink)); }
button:disabled { color: var(--disabled-ink); cursor: default; }
button.primary:disabled { background: var(--disabled-fill); }
@media (prefers-reduced-motion: no-preference) {
  .history-dialog[open] { animation: appear 150ms ease-out; }
  @keyframes appear { from { opacity: 0; transform: translateY(.25rem); } }
}
@media (forced-colors: active) { button { border-color: ButtonText; } }
</style>
