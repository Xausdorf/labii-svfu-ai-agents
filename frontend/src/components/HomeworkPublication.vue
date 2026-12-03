<script setup>
import { onMounted, ref } from "vue";
import { dueLabel } from "../homework.js";
import Icon from "./Icon.vue";
import "./homework.css";

const props = defineProps({
  preview: { type: Object, required: true },
  call: { type: Function, required: true },
  cancelLabel: { type: String, default: "Вернуться к редактированию" },
});
const emit = defineEmits(["cancelled", "published"]);
const dialog = ref(null);
const pending = ref("");
const error = ref("");

onMounted(() => dialog.value.showModal());

function reference() {
  const { assignment: { id, version }, token } = props.preview;
  return { id, version, token };
}

async function cancelPreview() {
  if (pending.value) return;
  pending.value = "cancel";
  let assignment;
  let cancelError;
  try {
    ({ assignment } = await props.call("cancel", reference()));
  } catch (problem) {
    if (problem.code !== "homework_unavailable") cancelError = problem.message;
  } finally {
    dialog.value.close();
    emit(assignment?.publicationId ? "published" : "cancelled", assignment, cancelError);
    pending.value = "";
  }
}

async function publish() {
  if (pending.value) return;
  const fields = reference();
  pending.value = "publish";
  error.value = "";
  try {
    let result;
    try {
      result = await props.call("confirm", fields);
    } catch (problem) {
      if (problem.status && problem.status < 500) throw problem;
      error.value = "Проверяем статус публикации…";
      result = await props.call("detail", { id: fields.id }).catch(() => null);
      if (!result?.assignment.publicationId || result.assignment.version !== fields.version) {
        error.value = "Статус пока не подтверждён. Повторите подтверждение.";
        return;
      }
    }
    dialog.value.close();
    emit("published", result.assignment);
  } catch (problem) {
    error.value = problem.message;
  } finally {
    pending.value = "";
  }
}
</script>

<template>
  <dialog ref="dialog" class="hw-dialog" aria-labelledby="hw-preview" @cancel.prevent="cancelPreview">
    <div class="hw-dialog-head">
      <div><p class="hw-muted">Предпросмотр публикации</p><h2 id="hw-preview">{{ preview.assignment.title }}</h2></div>
      <button type="button" class="hw-button hw-icon-button" aria-label="Закрыть предпросмотр" :disabled="Boolean(pending)" @click="cancelPreview"><Icon name="close" /></button>
    </div>
    <dl class="hw-details hw-preview-meta">
      <div><dt>Курс</dt><dd>{{ preview.assignment.course }}</dd></div>
      <div><dt>Группа</dt><dd>{{ preview.assignment.group }}</dd></div>
      <div><dt>Срок сдачи</dt><dd>{{ dueLabel(preview.assignment.dueAt) }} по Якутску</dd></div>
    </dl>
    <section><h3>Условие</h3><p class="hw-read-text">{{ preview.assignment.body }}</p></section>
    <section><h3>Формат сдачи</h3><p>{{ preview.assignment.format }}</p></section>
    <section><h3>Критерии</h3><dl class="hw-rubric-read">
      <div v-for="(item, index) in preview.assignment.criteria" :key="index"><dt>{{ item.title }}</dt><dd>{{ item.max }} балл.</dd></div>
    </dl></section>
    <p v-if="error" class="hw-error" role="status">{{ error }}</p>
    <footer class="hw-actions">
      <button type="button" class="hw-button" :disabled="Boolean(pending)" autofocus @click="cancelPreview">{{ cancelLabel }}</button>
      <button type="button" class="hw-button hw-primary" :disabled="Boolean(pending)" @click="publish">
        {{ pending === "publish" ? "Публикуем…" : "Опубликовать для " + preview.assignment.group }}
      </button>
    </footer>
  </dialog>
</template>
